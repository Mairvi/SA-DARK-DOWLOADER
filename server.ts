import 'dotenv/config';
import express from 'express';
import fs from 'fs';
import path from 'path';
import { execFile, spawn, type ChildProcess } from 'child_process';
import { promisify } from 'util';
import { fileURLToPath } from 'url';

const execFileAsync = promisify(execFile);
const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const PORT = Number(process.env.PORT || 3000);
const IS_PROD = process.env.NODE_ENV === 'production';

let botProcess: ChildProcess | null = null;
let botStatus: 'starting' | 'running' | 'stopped' | 'error' = 'stopped';
let botUsername: string | null = null;
let lastBotExitCode: number | null = null;
let lastBotError = '';
let restartTimer: NodeJS.Timeout | null = null;
let restartAttempt = 0;
let shuttingDown = false;
let fatalConfigError = false;
const SERVER_STARTED_AT = Date.now();

function cleanEnvValue(value: string | undefined): string {
  const trimmed = (value || '').trim();
  if (
    trimmed.length >= 2 &&
    trimmed[0] === trimmed[trimmed.length - 1] &&
    (trimmed[0] === '"' || trimmed[0] === "'")
  ) {
    return trimmed.slice(1, -1).trim();
  }
  return trimmed;
}

function resolvePythonExecutable(): string {
  const candidates = [
    path.join(__dirname, '.venv', 'bin', 'python'),
    path.join(__dirname, '.venv', 'bin', 'python3'),
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return 'python3';
}

async function fetchBotIdentity(): Promise<void> {
  const token = cleanEnvValue(process.env.BOT_TOKEN);
  if (!token || token === 'YOUR_TELEGRAM_BOT_TOKEN_HERE') return;
  try {
    const resp = await fetch(`https://api.telegram.org/bot${token}/getMe`);
    const data = (await resp.json()) as { ok?: boolean; result?: { username?: string } };
    if (data.ok && data.result?.username) {
      botUsername = `@${data.result.username}`;
    }
  } catch {
    // Non-fatal
  }
}

async function runBridgeCommand<T>(args: string[], timeoutMs = 120000): Promise<{ ok: boolean; data?: T; error?: string }> {
  const pythonBin = resolvePythonExecutable();
  const bridgeScript = path.join(__dirname, 'services', 'web_bridge.py');
  try {
    const { stdout } = await execFileAsync(pythonBin, [bridgeScript, ...args], {
      cwd: __dirname,
      timeout: timeoutMs,
      maxBuffer: 4 * 1024 * 1024,
    });
    const lines = stdout.trim().split('\n').filter(Boolean);
    const lastLine = lines[lines.length - 1] || '{}';
    return JSON.parse(lastLine);
  } catch (err: unknown) {
    const execErr = err as { stdout?: string; stderr?: string; message?: string };
    const out = (execErr.stdout || '').trim();
    if (out) {
      const lines = out.split('\n').filter(Boolean);
      try {
        return JSON.parse(lines[lines.length - 1]);
      } catch {
        // fallback below
      }
    }
    return {
      ok: false,
      error: execErr.stderr?.trim() || execErr.message || 'Execution failed.',
    };
  }
}

function startTelegramBot(): void {
  if (shuttingDown || botProcess || fatalConfigError) {
    return;
  }

  const token = cleanEnvValue(process.env.BOT_TOKEN);
  if (!token || token === 'YOUR_TELEGRAM_BOT_TOKEN_HERE') {
    botStatus = 'stopped';
    lastBotError = 'BOT_TOKEN is not configured in .env or Railway Variables';
    console.warn('[bot-supervisor] BOT_TOKEN not configured; skipping bot startup.');
    return;
  }

  const pythonBin = resolvePythonExecutable();
  const mainScript = path.join(__dirname, 'main.py');

  botStatus = 'starting';
  lastBotError = '';

  let child: ChildProcess;
  try {
    child = spawn(pythonBin, [mainScript], {
      cwd: __dirname,
      env: {
        ...process.env,
        BOT_TOKEN: token,
        PYTHONUNBUFFERED: '1',
        DISABLE_BOT_HEALTH_SERVER: '1',
      },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
  } catch (err) {
    botStatus = 'error';
    lastBotError = err instanceof Error ? err.message : String(err);
    console.error('[bot-supervisor] Failed to spawn Python bot:', lastBotError);
    return;
  }

  botProcess = child;

  child.on('error', (err) => {
    botProcess = null;
    botStatus = 'error';
    lastBotError = `Failed to launch ${pythonBin}: ${err.message}`;
    console.error(`[bot-supervisor] ${lastBotError}`);
  });

  child.stdout?.on('data', (chunk: Buffer) => {
    const line = chunk.toString('utf8').trim();
    if (!line) return;
    if (line.includes('Bot polling started successfully')) {
      botStatus = 'running';
      restartAttempt = 0;
    }
    if (line.includes('401 Unauthorized')) {
      fatalConfigError = true;
      lastBotError = 'Telegram rejected BOT_TOKEN (401 Unauthorized). Check Railway Variables.';
    }
    console.log(`[telegram-bot] ${line}`);
  });

  child.stderr?.on('data', (chunk: Buffer) => {
    const line = chunk.toString('utf8').trim();
    if (!line) return;
    lastBotError = line.slice(-300);
    if (line.includes('401 Unauthorized') || line.includes('BOT_TOKEN is missing')) {
      fatalConfigError = true;
    }
    console.error(`[telegram-bot:err] ${line}`);
  });

  child.on('exit', (code) => {
    botProcess = null;
    lastBotExitCode = code;
    if (shuttingDown) {
      botStatus = 'stopped';
      return;
    }
    if (fatalConfigError) {
      botStatus = 'error';
      console.error('[bot-supervisor] Fatal BOT_TOKEN error detected; halting automatic restarts.');
      return;
    }
    botStatus = code === 0 ? 'stopped' : 'error';
    const delayMs = Math.min(5000 * Math.pow(2, restartAttempt), 60000);
    restartAttempt += 1;
    console.warn(`[bot-supervisor] Telegram bot exited with code ${code}. Restarting in ${Math.round(delayMs / 1000)}s...`);
    restartTimer = setTimeout(() => {
      restartTimer = null;
      startTelegramBot();
    }, delayMs);
  });
}

function stopTelegramBot(): void {
  shuttingDown = true;
  if (restartTimer) {
    clearTimeout(restartTimer);
    restartTimer = null;
  }
  if (botProcess && !botProcess.killed) {
    botProcess.kill('SIGTERM');
  }
}

async function createServer(): Promise<void> {
  const app = express();
  app.use(express.json());

  app.get('/api/health', (_req, res) => {
    res.status(200).json({
      ok: true,
      service: 'SA DARK DOWNLOADER',
      botStatus,
      uptimeSeconds: Math.round((Date.now() - SERVER_STARTED_AT) / 1000),
    });
  });

  const ALLOWLISTED_PROJECT_FILES: ReadonlyArray<{ path: string; summary: string }> = [
    { path: 'main.py', summary: 'Async bot entrypoint, Dispatcher, health server & polling resilience' },
    { path: 'config.py', summary: 'Environment loader with strict numeric ADMIN_IDS authorization' },
    { path: 'database/__init__.py', summary: 'Database package exports' },
    { path: 'database/db.py', summary: 'Async SQLite WAL schema, settings, users, downloads & required_groups CRUD' },
    { path: 'handlers/__init__.py', summary: 'Handlers package exports' },
    { path: 'handlers/middlewares.py', summary: 'User registration, ban guard, maintenance mode & force-join lock gate' },
    { path: 'handlers/start.py', summary: '/start, /help, /stats, /cancel, Verify callback & non-admin /admin denial' },
    { path: 'handlers/callbacks.py', summary: 'Inline menu buttons & active job cancel handler' },
    { path: 'handlers/download.py', summary: 'URL detection, metadata preview, quality selection, progress & cleanup' },
    { path: 'handlers/admin.py', summary: '/admin-only panel, required groups CRUD, custom counts & live settings' },
    { path: 'keyboards/__init__.py', summary: 'Keyboards package exports' },
    { path: 'keyboards/inline.py', summary: 'Inline keyboard builders including Verify & ALL/1/2/3 count selector' },
    { path: 'services/__init__.py', summary: 'Services package exports' },
    { path: 'services/downloader.py', summary: 'yt-dlp + FFmpeg async media extractor & downloader' },
    { path: 'services/force_join.py', summary: 'Telegram link normalization & real get_chat_member verification' },
    { path: 'services/queue_manager.py', summary: 'Concurrency semaphore, pending token store & cancellation registry' },
    { path: 'services/web_bridge.py', summary: 'JSON CLI bridge for Express console API endpoints' },
    { path: 'utils/__init__.py', summary: 'Utilities package exports' },
    { path: 'utils/validators.py', summary: 'Strict TikTok/YouTube URL validation & SSRF protection' },
    { path: 'utils/formatters.py', summary: 'HTML escaping, byte/duration formatting & progress bar' },
    { path: 'utils/rate_limiter.py', summary: 'Per-user sliding request cooldown' },
    { path: 'utils/cleanup.py', summary: 'Isolated temp directory & stale file cleanup' },
    { path: 'utils/logger.py', summary: 'Structured stdout logging setup' },
    { path: 'requirements.txt', summary: 'Pinned Python dependencies compatible with Python 3.11+' },
    { path: '.env.example', summary: 'Environment variable template (no real secrets)' },
    { path: 'README.md', summary: 'Setup, BotFather & VPS systemd deployment guide' },
    { path: 'tests/test_bot_workflow.py', summary: 'Automated unit & integration workflow tests' },
  ];

  app.get('/api/project-files', (_req, res) => {
    const files: Array<{ path: string; summary: string; content: string }> = [];
    for (const entry of ALLOWLISTED_PROJECT_FILES) {
      const fullPath = path.resolve(__dirname, entry.path);
      if (!fullPath.startsWith(__dirname + path.sep)) continue;
      if (!fs.existsSync(fullPath)) continue;
      try {
        files.push({
          path: entry.path,
          summary: entry.summary,
          content: fs.readFileSync(fullPath, 'utf8'),
        });
      } catch {
        // Skip unreadable entry
      }
    }
    res.json({ ok: true, files });
  });

  app.get('/api/bot-status', async (_req, res) => {
    let liveBotName = 'SA DARK DOWNLOADER';
    try {
      const cfgRes = await runBridgeCommand<{ settings?: { bot_name?: string } }>(['config_get'], 5000);
      if (cfgRes.ok && cfgRes.data?.settings?.bot_name) {
        liveBotName = cfgRes.data.settings.bot_name;
      }
    } catch {
      // Fallback to default brand name
    }
    res.json({
      botName: liveBotName,
      botUsername,
      status: botStatus,
      adminIds: cleanEnvValue(process.env.ADMIN_IDS)
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
      adminUsernames: cleanEnvValue(process.env.ADMIN_USERNAMES)
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
      lastExitCode: lastBotExitCode,
      lastError: lastBotError || null,
    });
  });

  app.post('/api/inspect', async (req, res) => {
    const url = typeof req.body?.url === 'string' ? req.body.url.trim() : '';
    if (!url) {
      res.status(400).json({ ok: false, error: 'Please provide a TikTok or YouTube URL.' });
      return;
    }
    const result = await runBridgeCommand(['inspect', url], 45000);
    res.status(result.ok ? 200 : 400).json(result);
  });

  app.get('/api/download', async (req, res) => {
    const url = typeof req.query.url === 'string' ? req.query.url.trim() : '';
    const quality = typeof req.query.quality === 'string' ? req.query.quality.trim() : '';
    if (!url || !quality || !/^[a-z0-9_]+$/i.test(quality)) {
      res.status(400).json({ ok: false, error: 'Valid url and quality parameters are required.' });
      return;
    }

    const result = await runBridgeCommand<{
      file_path: string;
      job_dir: string;
      file_name: string;
      title: string;
      is_audio: boolean;
    }>(['download', url, quality], 180000);

    if (!result.ok || !result.data) {
      res.status(400).json({ ok: false, error: result.error || 'Download failed.' });
      return;
    }

    const { file_path, job_dir, title, is_audio } = result.data;
    const ext = path.extname(file_path) || (is_audio ? '.mp3' : '.mp4');
    const safeBase = (title || 'sahil_download')
      .replace(/[^\w\s-]/g, '')
      .trim()
      .replace(/\s+/g, '_')
      .slice(0, 60) || 'sahil_download';

    const cleanup = () => {
      fs.rm(job_dir, { recursive: true, force: true }, () => {});
    };

    res.download(file_path, `${safeBase}${ext}`, (err) => {
      cleanup();
      if (err && !res.headersSent) {
        res.status(500).json({ ok: false, error: 'Failed to stream downloaded file.' });
      }
    });
  });

  app.get('/api/admin-stats', async (_req, res) => {
    const result = await runBridgeCommand(['stats'], 15000);
    res.status(result.ok ? 200 : 500).json(result);
  });

  app.get('/api/admin/config', async (_req, res) => {
    const result = await runBridgeCommand(['config_get'], 15000);
    res.status(result.ok ? 200 : 500).json(result);
  });

  app.put('/api/admin/settings', async (req, res) => {
    const result = await runBridgeCommand(['settings_save', JSON.stringify(req.body || {})], 15000);
    res.status(result.ok ? 200 : 400).json(result);
  });

  app.post('/api/admin/groups', async (req, res) => {
    const result = await runBridgeCommand(['group_add', JSON.stringify(req.body || {})], 15000);
    res.status(result.ok ? 200 : 400).json(result);
  });

  app.put('/api/admin/groups/:id', async (req, res) => {
    const id = String(req.params.id || '');
    const result = await runBridgeCommand(['group_update', id, JSON.stringify(req.body || {})], 15000);
    res.status(result.ok ? 200 : 400).json(result);
  });

  app.delete('/api/admin/groups/:id', async (req, res) => {
    const id = String(req.params.id || '');
    const result = await runBridgeCommand(['group_delete', id], 15000);
    res.status(result.ok ? 200 : 400).json(result);
  });

  if (!IS_PROD) {
    const { createServer: createViteServer } = await import('vite');
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    const distDir = path.join(__dirname, 'dist');
    app.use(express.static(distDir));
    app.get('*', (_req, res) => {
      res.sendFile(path.join(distDir, 'index.html'));
    });
  }

  const server = app.listen(PORT, '0.0.0.0', () => {
    console.log(`[server] SA DARK DOWNLOADER console listening on port ${PORT}`);
    void fetchBotIdentity();
    startTelegramBot();
  });

  const handleShutdown = () => {
    stopTelegramBot();
    server.close(() => process.exit(0));
  };

  process.on('SIGINT', handleShutdown);
  process.on('SIGTERM', handleShutdown);
}

createServer().catch((err) => {
  console.error('Failed to start server:', err);
  process.exit(1);
});
