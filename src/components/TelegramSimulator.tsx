import { useEffect, useRef, useState } from 'react';
import { Send, RotateCcw, Download, ExternalLink, Loader2 } from 'lucide-react';

interface QualityOption {
  key: string;
  label: string;
  estimated_bytes: number | null;
  is_audio: boolean;
  height: number | null;
}

interface MediaInfoData {
  url: string;
  platform: 'tiktok' | 'youtube';
  is_short: boolean;
  title: string;
  uploader: string;
  duration: number | null;
  thumbnail_url: string | null;
  options: QualityOption[];
}

interface BotStatusData {
  botName: string;
  botUsername: string | null;
  status: 'starting' | 'running' | 'stopped' | 'error';
  adminIds: string[];
  adminUsernames: string[];
}

interface AdminStatsPayload {
  stats: {
    total_users: number;
    active_users_24h: number;
    total_downloads: number;
    successful_downloads: number;
    tiktok_downloads: number;
    youtube_downloads: number;
    mp3_downloads: number;
    total_bytes: number;
    maintenance_mode: boolean;
  };
}

interface InlineButton {
  id: string;
  label: string;
  action: string;
  url?: string;
  qualityKey?: string;
}

interface ChatItem {
  id: string;
  sender: 'bot' | 'user';
  text: string;
  thumbnailUrl?: string | null;
  meta?: string;
  buttons?: InlineButton[][];
}

const WELCOME_TEXT = `👋 Welcome to SAHIL OFFICIAL DOWNLOADER!

🎬 Download TikTok & YouTube videos easily.
⚡ Fast processing
🔥 High-quality downloads
💎 Easy to use`;

function formatBytes(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return 'Unknown';
  const units = ['B', 'KB', 'MB', 'GB'];
  let val = bytes;
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i += 1;
  }
  return i <= 1 ? `${Math.round(val)} ${units[i]}` : `${val.toFixed(1)} ${units[i]}`;
}

function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || seconds < 0) return 'Unknown';
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

const MAIN_MENU_BUTTONS: InlineButton[][] = [
  [
    { id: 'tt', label: '🎵 TikTok Downloader', action: 'menu:tiktok' },
    { id: 'yt', label: '▶️ YouTube Downloader', action: 'menu:youtube' },
  ],
  [
    { id: 'st', label: '📊 Live Bot Stats', action: 'menu:stats' },
    { id: 'hp', label: 'ℹ️ Help & Support', action: 'menu:help' },
  ],
  [{ id: 'dv', label: '👨‍💻 Developer', action: 'menu:developer' }],
];

export default function TelegramSimulator() {
  const [inputText, setInputText] = useState('');
  const [busy, setBusy] = useState(false);
  const [botStatus, setBotStatus] = useState<BotStatusData | null>(null);
  const [messages, setMessages] = useState<ChatItem[]>([
    {
      id: 'init-1',
      sender: 'bot',
      text: WELCOME_TEXT,
      buttons: MAIN_MENU_BUTTONS,
    },
  ]);

  const scrollRef = useRef<HTMLDivElement | null>(null);

  const loadBotStatus = async () => {
    try {
      const resp = await fetch('/api/bot-status');
      if (resp.ok) {
        const data = (await resp.json()) as BotStatusData;
        setBotStatus(data);
      }
    } catch {
      // ignore transient network errors
    }
  };

  useEffect(() => {
    void loadBotStatus();
    const id = window.setInterval(loadBotStatus, 6000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages]);

  const appendMessage = (msg: Omit<ChatItem, 'id'>) => {
    setMessages((prev) => [
      ...prev,
      { ...msg, id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}` },
    ]);
  };

  const resetChat = () => {
    setMessages([
      {
        id: `reset-${Date.now()}`,
        sender: 'bot',
        text: WELCOME_TEXT,
        buttons: MAIN_MENU_BUTTONS,
      },
    ]);
  };

  const inspectRealUrl = async (rawUrl: string) => {
    setBusy(true);
    appendMessage({
      sender: 'bot',
      text: '🔍 Fetching real title, creator, duration, and formats via yt-dlp...',
    });

    try {
      const resp = await fetch('/api/inspect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: rawUrl }),
      });
      const json = (await resp.json()) as {
        ok: boolean;
        data?: MediaInfoData;
        error?: string;
      };

      if (!json.ok || !json.data) {
        appendMessage({
          sender: 'bot',
          text: `❌ Extraction Failed\n\n${json.error || 'Could not extract video metadata.'}`,
          buttons: [[{ id: 'home', label: '⬅️ Main Menu', action: 'menu:home' }]],
        });
        return;
      }

      const info = json.data;
      const badge =
        info.platform === 'tiktok'
          ? '🎵 TikTok'
          : info.is_short
          ? '📱 YouTube Shorts'
          : '▶️ YouTube';

      const optionRows: InlineButton[][] = info.options.map((opt) => {
        const icon = opt.is_audio
          ? '🎧'
          : opt.key === 'tt_nowm'
          ? '💧'
          : opt.key === 'tt_wm'
          ? '🏷️'
          : '🎬';
        const sizeTxt = opt.estimated_bytes ? ` · ~${formatBytes(opt.estimated_bytes)}` : '';
        return [
          {
            id: `opt-${opt.key}`,
            label: `${icon} ${opt.label}${sizeTxt}`,
            action: 'download',
            url: info.url,
            qualityKey: opt.key,
          },
        ];
      });
      optionRows.push([{ id: 'cancel', label: '❌ Cancel', action: 'menu:home' }]);

      appendMessage({
        sender: 'bot',
        thumbnailUrl: info.thumbnail_url,
        text:
          `${badge} Detected\n\n` +
          `🎬 Title: ${info.title}\n` +
          `👤 Creator: ${info.uploader}\n` +
          `⏱ Duration: ${formatDuration(info.duration)}\n\n` +
          `Select a format below to download the real file:`,
        meta: info.url,
        buttons: optionRows,
      });
    } catch {
      appendMessage({
        sender: 'bot',
        text: '❌ Network error communicating with backend extractor.',
      });
    } finally {
      setBusy(false);
    }
  };

  const triggerRealDownload = async (url: string, qualityKey: string, label: string) => {
    setBusy(true);
    appendMessage({
      sender: 'bot',
      text: `⬇️ Downloading real file with yt-dlp & FFmpeg...\nFormat: ${label}`,
    });

    try {
      const downloadUrl = `/api/download?url=${encodeURIComponent(url)}&quality=${encodeURIComponent(
        qualityKey
      )}`;
      const resp = await fetch(downloadUrl);
      if (!resp.ok) {
        const errBody = (await resp.json().catch(() => ({}))) as { error?: string };
        appendMessage({
          sender: 'bot',
          text: `❌ Download Failed\n\n${errBody.error || 'Unable to download this media.'}`,
        });
        return;
      }

      const disposition = resp.headers.get('content-disposition') || '';
      const match = disposition.match(/filename="?([^"]+)"?/i);
      const filename = match ? match[1] : `sahil_download.${qualityKey === 'mp3' ? 'mp3' : 'mp4'}`;
      const blob = await resp.blob();
      const objectUrl = URL.createObjectURL(blob);

      const anchor = document.createElement('a');
      anchor.href = objectUrl;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 15000);

      appendMessage({
        sender: 'bot',
        text:
          `✅ Real File Ready & Downloaded\n\n` +
          `• File: ${filename}\n` +
          `• Size: ${formatBytes(blob.size)}\n` +
          `• Server temp files deleted automatically.`,
        buttons: MAIN_MENU_BUTTONS,
      });
    } catch {
      appendMessage({
        sender: 'bot',
        text: '❌ Download failed while streaming from server.',
      });
    } finally {
      setBusy(false);
    }
  };

  const handleAction = async (btn: InlineButton) => {
    if (busy) return;

    if (btn.action === 'download' && btn.url && btn.qualityKey) {
      await triggerRealDownload(btn.url, btn.qualityKey, btn.label);
      return;
    }

    if (btn.action === 'menu:home') {
      appendMessage({ sender: 'bot', text: WELCOME_TEXT, buttons: MAIN_MENU_BUTTONS });
      return;
    }

    if (btn.action === 'menu:tiktok') {
      appendMessage({
        sender: 'bot',
        text:
          '🎵 TikTok Downloader\n\nPaste any public TikTok video link below to inspect real title, creator, duration, and download without watermark, with watermark, or MP3 audio.',
        buttons: [[{ id: 'bk', label: '⬅️ Back to Menu', action: 'menu:home' }]],
      });
      return;
    }

    if (btn.action === 'menu:youtube') {
      appendMessage({
        sender: 'bot',
        text:
          '▶️ YouTube & Shorts Downloader\n\nPaste any public YouTube or Shorts link below to inspect real title, creator, duration, and download in 360p–1080p MP4 or MP3.',
        buttons: [[{ id: 'bk', label: '⬅️ Back to Menu', action: 'menu:home' }]],
      });
      return;
    }

    if (btn.action === 'menu:stats') {
      setBusy(true);
      try {
        const resp = await fetch('/api/admin-stats');
        const json = (await resp.json()) as { ok: boolean; data?: AdminStatsPayload };
        if (json.ok && json.data) {
          const s = json.data.stats;
          appendMessage({
            sender: 'bot',
            text:
              `📊 Live SQLite Database Statistics\n\n` +
              `• Total Registered Users: ${s.total_users}\n` +
              `• Active Users (24h): ${s.active_users_24h}\n` +
              `• Successful Downloads: ${s.successful_downloads}\n` +
              `• TikTok Downloads: ${s.tiktok_downloads}\n` +
              `• YouTube Downloads: ${s.youtube_downloads}\n` +
              `• MP3 Extractions: ${s.mp3_downloads}\n` +
              `• Total Data Served: ${formatBytes(s.total_bytes)}\n` +
              `• Maintenance Mode: ${s.maintenance_mode ? 'ENABLED' : 'DISABLED'}`,
            buttons: [[{ id: 'bk', label: '⬅️ Back to Menu', action: 'menu:home' }]],
          });
        }
      } finally {
        setBusy(false);
      }
      return;
    }

    if (btn.action === 'menu:help') {
      appendMessage({
        sender: 'bot',
        text:
          'ℹ️ Help & Support\n\n' +
          '1. Message your live Telegram bot directly or paste a link here.\n' +
          '2. Inspect real Title, Creator, Duration, and sizes.\n' +
          '3. Select your quality or MP3 audio.\n' +
          '4. Admin commands (/admin, /ban, /unban, /broadcast, /maintenance) are locked to TELE ID 7666927782 (@sahilmairvi).',
        buttons: [[{ id: 'bk', label: '⬅️ Back to Menu', action: 'menu:home' }]],
      });
      return;
    }

    if (btn.action === 'menu:developer') {
      appendMessage({
        sender: 'bot',
        text:
          '👨‍💻 Developer Information\n\n' +
          '• Bot Name: SAHIL OFFICIAL DOWNLOADER\n' +
          '• Admin ID: 7666927782\n' +
          '• Username: @sahilmairvi\n' +
          '• Engine: aiogram 3.17 · yt-dlp · FFmpeg · SQLite',
        buttons: [[{ id: 'bk', label: '⬅️ Back to Menu', action: 'menu:home' }]],
      });
    }
  };

  const handleSubmit = async (raw: string) => {
    const trimmed = raw.trim();
    if (!trimmed || busy) return;
    setInputText('');
    appendMessage({ sender: 'user', text: trimmed });

    if (trimmed === '/start') {
      await handleAction({ id: 'h', label: '', action: 'menu:home' });
      return;
    }
    if (trimmed === '/help') {
      await handleAction({ id: 'hp', label: '', action: 'menu:help' });
      return;
    }
    if (trimmed === '/stats') {
      await handleAction({ id: 'st', label: '', action: 'menu:stats' });
      return;
    }

    await inspectRealUrl(trimmed);
  };

  const tgUsernameClean = botStatus?.botUsername?.replace(/^@/, '') || '';

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
      <div className="lg:col-span-7 bg-slate-900 border border-slate-800 rounded-xl overflow-hidden flex flex-col h-[660px]">
        <div className="px-4 py-3 border-b border-slate-800 flex items-center justify-between gap-4 bg-slate-900">
          <div className="min-w-0">
            <h2 className="text-sm font-semibold text-slate-100 truncate">
              Live Bot &amp; Real Extractor Console
            </h2>
            <p className="text-xs text-slate-400 truncate">
              {botStatus?.botUsername || '@sa_official_downloader_bot'} · Bot Polling:{' '}
              <span
                className={
                  botStatus?.status === 'running'
                    ? 'text-emerald-400 font-medium'
                    : 'text-amber-400 font-medium'
                }
              >
                {botStatus?.status === 'running' ? 'Running Live' : botStatus?.status || 'Checking'}
              </span>{' '}
              · Admin: 7666927782 (@sahilmairvi)
            </p>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {tgUsernameClean && (
              <a
                href={`https://t.me/${tgUsernameClean}`}
                target="_blank"
                rel="noreferrer"
                className="px-3 py-1.5 text-xs font-medium rounded-lg bg-sky-500/10 border border-sky-500/40 text-sky-300 hover:bg-sky-500/20 transition-colors flex items-center gap-1.5 whitespace-nowrap shrink-0"
              >
                <ExternalLink className="w-3.5 h-3.5" />
                Open in Telegram
              </a>
            )}
            <button
              type="button"
              onClick={resetChat}
              className="px-3 py-1.5 text-xs font-medium rounded-lg bg-slate-800 border border-slate-700 text-slate-300 hover:text-white transition-colors flex items-center gap-1.5 whitespace-nowrap shrink-0"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              Reset
            </button>
          </div>
        </div>

        <div ref={scrollRef} className="flex-1 overflow-y-auto p-4 space-y-4 bg-slate-950/70">
          {messages.map((msg) => (
            <div
              key={msg.id}
              className={`flex flex-col ${msg.sender === 'user' ? 'items-end' : 'items-start'}`}
            >
              <div
                className={`max-w-[90%] rounded-xl overflow-hidden text-sm leading-relaxed ${
                  msg.sender === 'user'
                    ? 'bg-sky-600 text-white px-4 py-3'
                    : 'bg-slate-900 border border-slate-800 text-slate-100'
                }`}
              >
                {msg.thumbnailUrl && (
                  <img
                    src={msg.thumbnailUrl}
                    alt="Video thumbnail"
                    referrerPolicy="no-referrer"
                    className="w-full max-h-48 object-cover border-b border-slate-800"
                  />
                )}
                <div className={msg.sender === 'bot' ? 'px-4 py-3 whitespace-pre-wrap' : 'whitespace-pre-wrap'}>
                  {msg.text}
                  {msg.meta && (
                    <p className="mt-2 pt-2 border-t border-slate-800 text-xs font-mono text-slate-400 break-all">
                      {msg.meta}
                    </p>
                  )}
                </div>
              </div>

              {msg.buttons && msg.buttons.length > 0 && (
                <div className="mt-2 w-full max-w-[90%] space-y-1.5">
                  {msg.buttons.map((row, rIdx) => (
                    <div key={rIdx} className="flex gap-1.5">
                      {row.map((btn) => (
                        <button
                          key={btn.id}
                          type="button"
                          disabled={busy}
                          onClick={() => void handleAction(btn)}
                          className="flex-1 px-3 py-2 text-xs font-medium bg-slate-800/90 hover:bg-slate-700 disabled:opacity-50 border border-slate-700 text-slate-100 rounded-lg transition-colors text-center truncate flex items-center justify-center gap-1.5"
                        >
                          {btn.action === 'download' && <Download className="w-3.5 h-3.5 shrink-0" />}
                          <span className="truncate">{btn.label}</span>
                        </button>
                      ))}
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void handleSubmit(inputText);
          }}
          className="p-3 border-t border-slate-800 bg-slate-900 flex items-center gap-2"
        >
          <input
            type="text"
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            disabled={busy}
            placeholder="Paste a real TikTok or YouTube URL (or /start, /stats, /help)..."
            className="flex-1 bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3.5 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none disabled:opacity-60"
          />
          <button
            type="submit"
            disabled={busy}
            className="px-4 py-2.5 bg-sky-500 hover:bg-sky-400 disabled:opacity-60 text-slate-950 font-semibold text-sm rounded-lg transition-colors flex items-center gap-1.5 whitespace-nowrap shrink-0"
          >
            {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
            {busy ? 'Working' : 'Fetch'}
          </button>
        </form>
      </div>

      <div className="lg:col-span-5 space-y-6">
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-5">
          <h3 className="text-sm font-semibold text-slate-100">Test With Real Public URL</h3>
          <p className="mt-1 text-xs text-slate-400">
            Calls live yt-dlp and FFmpeg on the server to extract actual Title, Creator, Duration, and download real MP4/MP3 files.
          </p>
          <div className="mt-4 space-y-2">
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void handleSubmit('https://www.tiktok.com/@tiktok/video/7106594312292453675')
              }
              className="w-full text-left px-3.5 py-2.5 rounded-lg bg-slate-950 hover:bg-slate-800/80 disabled:opacity-50 border border-slate-800 transition-colors"
            >
              <div className="text-xs font-medium text-slate-200">Real TikTok Video (No Watermark / Watermark / MP3)</div>
              <div className="text-xs font-mono text-slate-400 truncate mt-0.5">
                https://www.tiktok.com/@tiktok/video/7106594312292453675
              </div>
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleSubmit('/stats')}
              className="w-full text-left px-3.5 py-2.5 rounded-lg bg-slate-950 hover:bg-slate-800/80 disabled:opacity-50 border border-slate-800 transition-colors"
            >
              <div className="text-xs font-medium text-slate-200">Check Live SQLite Bot Statistics</div>
              <div className="text-xs font-mono text-slate-400 truncate mt-0.5">/stats</div>
            </button>
          </div>
        </div>

        <div className="bg-slate-900 border border-slate-800 rounded-xl p-5">
          <h3 className="text-sm font-semibold text-slate-100">Active Telegram Bot Configuration</h3>
          <div className="mt-3 divide-y divide-slate-800 text-xs">
            <div className="py-2.5 flex items-center justify-between gap-4">
              <span className="text-slate-300">Bot Handle</span>
              <span className="font-mono text-slate-200">
                {botStatus?.botUsername || '@sa_official_downloader_bot'}
              </span>
            </div>
            <div className="py-2.5 flex items-center justify-between gap-4">
              <span className="text-slate-300">Bot Process State</span>
              <span className="font-mono text-emerald-400">
                {botStatus?.status || 'checking'}
              </span>
            </div>
            <div className="py-2.5 flex items-center justify-between gap-4">
              <span className="text-slate-300">Allowed Admin ID</span>
              <span className="font-mono text-slate-200">
                {botStatus?.adminIds.join(', ') || '7666927782'}
              </span>
            </div>
            <div className="py-2.5 flex items-center justify-between gap-4">
              <span className="text-slate-300">Allowed Admin Username</span>
              <span className="font-mono text-slate-200">
                {botStatus?.adminUsernames.map((u) => `@${u}`).join(', ') || '@sahilmairvi'}
              </span>
            </div>
            <div className="py-2.5 flex items-center justify-between gap-4">
              <span className="text-slate-300">Media Engine</span>
              <span className="font-mono text-slate-400">yt-dlp + FFmpeg</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
