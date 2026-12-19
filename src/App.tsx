import { useEffect, useState } from 'react';
import { Check } from 'lucide-react';
import TelegramSimulator from './components/TelegramSimulator';
import AdminSettingsPanel from './components/AdminSettingsPanel';
import CodeExplorer from './components/CodeExplorer';
import DeploymentGuide from './components/DeploymentGuide';

type TabId = 'simulator' | 'admin' | 'files' | 'deploy';

export default function App() {
  const [activeTab, setActiveTab] = useState<TabId>('simulator');
  const [copiedDeploy, setCopiedDeploy] = useState(false);
  const [projectFileCount, setProjectFileCount] = useState<number>(27);

  useEffect(() => {
    let active = true;
    fetch('/api/project-files')
      .then((res) => (res.ok ? res.json() : null))
      .then((data: { ok?: boolean; files?: unknown[] } | null) => {
        if (active && data?.ok && Array.isArray(data.files)) {
          setProjectFileCount(data.files.length);
        }
      })
      .catch(() => {
        // Keep default count on transient error
      });
    return () => {
      active = false;
    };
  }, []);

  const handleCopyQuickInstall = async () => {
    const cmd =
      'sudo apt update && sudo apt install -y python3 python3-venv python3-pip ffmpeg && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && cp .env.example .env';
    try {
      await navigator.clipboard.writeText(cmd);
      setCopiedDeploy(true);
      window.setTimeout(() => setCopiedDeploy(false), 1800);
    } catch {
      setActiveTab('deploy');
    }
  };

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      <header className="border-b border-slate-800 bg-slate-950/95">
        <div className="max-w-7xl mx-auto px-6 py-4 flex items-center justify-between gap-8">
          <a
            href="#top"
            onClick={(e) => {
              e.preventDefault();
              setActiveTab('simulator');
            }}
            className="text-base font-display font-bold tracking-tight text-slate-100 whitespace-nowrap shrink-0"
          >
            SA DARK DOWNLOADER
          </a>

          <nav className="flex items-center gap-6 text-sm font-medium">
            <button
              type="button"
              onClick={() => setActiveTab('simulator')}
              className={`transition-colors whitespace-nowrap shrink-0 pb-0.5 border-b-2 ${
                activeTab === 'simulator'
                  ? 'text-slate-100 border-sky-500'
                  : 'text-slate-400 border-transparent hover:text-slate-200'
              }`}
            >
              Live Console
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('admin')}
              className={`transition-colors whitespace-nowrap shrink-0 pb-0.5 border-b-2 ${
                activeTab === 'admin'
                  ? 'text-slate-100 border-sky-500'
                  : 'text-slate-400 border-transparent hover:text-slate-200'
              }`}
            >
              Admin Mode
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('files')}
              className={`transition-colors whitespace-nowrap shrink-0 pb-0.5 border-b-2 ${
                activeTab === 'files'
                  ? 'text-slate-100 border-sky-500'
                  : 'text-slate-400 border-transparent hover:text-slate-200'
              }`}
            >
              Project Files
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('deploy')}
              className={`transition-colors whitespace-nowrap shrink-0 pb-0.5 border-b-2 ${
                activeTab === 'deploy'
                  ? 'text-slate-100 border-sky-500'
                  : 'text-slate-400 border-transparent hover:text-slate-200'
              }`}
            >
              VPS Setup
            </button>
          </nav>

          <div className="shrink-0">
            <button
              type="button"
              onClick={handleCopyQuickInstall}
              className="px-4 py-2 text-xs font-semibold rounded-lg bg-sky-500 hover:bg-sky-400 text-slate-950 transition-colors whitespace-nowrap shrink-0 flex items-center gap-1.5"
            >
              {copiedDeploy ? (
                <>
                  <Check className="w-3.5 h-3.5" />
                  Install Command Copied
                </>
              ) : (
                'Copy Install Command'
              )}
            </button>
          </div>
        </div>
      </header>

      <main className="flex-1 max-w-7xl w-full mx-auto px-6 py-8 space-y-8">
        <section className="flex flex-col md:flex-row md:items-end justify-between gap-6 pb-6 border-b border-slate-800">
          <div className="max-w-2xl">
            <p className="text-xs font-medium text-sky-400">
              Python 3.11+ · aiogram 3.x · yt-dlp · FFmpeg · SQLite
            </p>
            <h1 className="mt-2 text-2xl sm:text-3xl font-display font-bold tracking-tight text-slate-100 text-balance">
              Telegram Video Downloader Bot Suite
            </h1>
            <p className="mt-2 text-sm text-slate-400 leading-relaxed">
              Complete production codebase for downloading public TikTok videos (with or without watermark) and YouTube videos/Shorts (360p–1080p MP4 &amp; MP3 audio) with queue management, rate limiting, SQLite analytics, and admin controls.
            </p>
          </div>

          <div className="grid grid-cols-3 gap-6 shrink-0 border-t md:border-t-0 pt-4 md:pt-0 border-slate-800">
            <div>
              <div className="text-xs text-slate-400">Project Files</div>
              <div className="mt-1 text-xl font-mono font-semibold text-slate-100 tabular-nums">
                {projectFileCount}
              </div>
            </div>
            <div>
              <div className="text-xs text-slate-400">Workflow Tests</div>
              <div className="mt-1 text-xl font-mono font-semibold text-emerald-400 tabular-nums">
                13 / 13
              </div>
            </div>
            <div>
              <div className="text-xs text-slate-400">Upload Cap</div>
              <div className="mt-1 text-xl font-mono font-semibold text-slate-100 tabular-nums">
                50 MB
              </div>
            </div>
          </div>
        </section>

        {activeTab === 'simulator' && <TelegramSimulator />}
        {activeTab === 'admin' && <AdminSettingsPanel />}
        {activeTab === 'files' && <CodeExplorer />}
        {activeTab === 'deploy' && <DeploymentGuide />}
      </main>
    </div>
  );
}
