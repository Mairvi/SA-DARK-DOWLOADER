import { useState } from 'react';
import { Check, Copy } from 'lucide-react';

interface CommandBlockProps {
  title: string;
  description: string;
  code: string;
}

function CommandBlock({ title, description, code }: CommandBlockProps) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Ignore clipboard failure
    }
  };

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden">
      <div className="px-5 py-3.5 border-b border-slate-800 flex items-center justify-between gap-4">
        <div>
          <h3 className="text-sm font-semibold text-slate-100">{title}</h3>
          <p className="text-xs text-slate-400 mt-0.5">{description}</p>
        </div>
        <button
          type="button"
          onClick={handleCopy}
          className="px-3 py-1.5 text-xs font-medium rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-100 transition-colors flex items-center gap-1.5 whitespace-nowrap shrink-0"
        >
          {copied ? (
            <>
              <Check className="w-3.5 h-3.5 text-emerald-400" />
              Copied
            </>
          ) : (
            <>
              <Copy className="w-3.5 h-3.5" />
              Copy
            </>
          )}
        </button>
      </div>
      <pre className="p-4 overflow-x-auto text-xs font-mono leading-relaxed text-slate-200 bg-slate-950/70">
        <code>{code}</code>
      </pre>
    </div>
  );
}

export default function DeploymentGuide() {
  const [botToken, setBotToken] = useState('');
  const [adminId, setAdminId] = useState('7666927782');
  const [devUsername, setDevUsername] = useState('@sahilmairvi');

  const generatedEnv = `BOT_TOKEN="${botToken.trim() || 'YOUR_TELEGRAM_BOT_TOKEN_HERE'}"
ADMIN_IDS="${adminId.trim() || '7666927782'}"
ADMIN_USERNAMES="${devUsername.trim().replace(/^@/, '') || 'sahilmairvi'}"
BOT_NAME="SAHIL OFFICIAL DOWNLOADER"
DEVELOPER_USERNAME="${devUsername.trim() || '@sahilmairvi'}"
SUPPORT_CONTACT="${devUsername.trim() || '@sahilmairvi'}"
DATABASE_PATH="data/bot.db"
TEMP_DIR="temp_downloads"
MAX_FILE_SIZE_MB="50"
RATE_LIMIT_SECONDS="10"
MAX_CONCURRENT_DOWNLOADS="3"
MAX_ACTIVE_PER_USER="1"`;

  return (
    <div className="space-y-6">
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-5">
        <h3 className="text-base font-semibold text-slate-100">
          01. Telegram BotFather Token &amp; Environment Builder
        </h3>
        <p className="text-xs text-slate-400 mt-1">
          Message @BotFather on Telegram with /newbot to generate your token, and @userinfobot for your numeric Admin ID.
        </p>

        <div className="mt-4 grid grid-cols-1 md:grid-cols-3 gap-4">
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Telegram Bot Token
            </label>
            <input
              type="password"
              value={botToken}
              onChange={(e) => setBotToken(e.target.value)}
              placeholder="1234567890:AAH..."
              className="w-full bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3 py-2 text-xs font-mono text-slate-100 placeholder:text-slate-500 focus:outline-none"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Admin Numeric User ID(s)
            </label>
            <input
              type="text"
              value={adminId}
              onChange={(e) => setAdminId(e.target.value)}
              placeholder="123456789"
              className="w-full bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3 py-2 text-xs font-mono text-slate-100 placeholder:text-slate-500 focus:outline-none"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Developer Handle
            </label>
            <input
              type="text"
              value={devUsername}
              onChange={(e) => setDevUsername(e.target.value)}
              placeholder="@SahilOfficialDev"
              className="w-full bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3 py-2 text-xs font-mono text-slate-100 placeholder:text-slate-500 focus:outline-none"
            />
          </div>
        </div>
      </div>

      <CommandBlock
        title="02. Generated .env Configuration"
        description="Save this inside /opt/sahil-downloader/.env with chmod 600 permissions."
        code={generatedEnv}
      />

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <CommandBlock
          title="03. Ubuntu / Debian Installation"
          description="Install Python 3.11+, FFmpeg, create virtual environment, and run tests."
          code={`sudo apt update && sudo apt install -y python3 python3-venv python3-pip ffmpeg git
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
python3 -m unittest discover -s tests -v
python main.py`}
        />

        <CommandBlock
          title="04. Production VPS Systemd Service"
          description="Keep SAHIL OFFICIAL DOWNLOADER running 24/7 with automatic restarts."
          code={`sudo tee /etc/systemd/system/sahil-downloader.service > /dev/null <<'EOF'
[Unit]
Description=SAHIL OFFICIAL DOWNLOADER Telegram Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=botuser
WorkingDirectory=/opt/sahil-downloader
ExecStart=/opt/sahil-downloader/.venv/bin/python /opt/sahil-downloader/main.py
Restart=always
RestartSec=5
EnvironmentFile=/opt/sahil-downloader/.env

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now sahil-downloader
sudo journalctl -u sahil-downloader -f`}
        />
      </div>
    </div>
  );
}
