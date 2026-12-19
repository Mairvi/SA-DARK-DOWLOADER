import { useEffect, useMemo, useState } from 'react';
import { Check, Copy, FileCode2, Loader2, Search } from 'lucide-react';

export interface ProjectFile {
  path: string;
  summary: string;
  content: string;
}

export default function CodeExplorer() {
  const [files, setFiles] = useState<ProjectFile[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedPath, setSelectedPath] = useState<string>('');
  const [query, setQuery] = useState('');
  const [copiedPath, setCopiedPath] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    fetch('/api/project-files')
      .then((resp) => resp.json())
      .then((json: { ok?: boolean; files?: ProjectFile[] }) => {
        if (!active) return;
        if (json.ok && Array.isArray(json.files) && json.files.length > 0) {
          setFiles(json.files);
          setSelectedPath(json.files[0].path);
        } else {
          setError('No project files were returned by the server.');
        }
      })
      .catch(() => {
        if (active) setError('Could not load project files from server.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const filteredFiles = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return files;
    return files.filter(
      (f) =>
        f.path.toLowerCase().includes(q) ||
        f.summary.toLowerCase().includes(q)
    );
  }, [files, query]);

  const activeFile: ProjectFile | undefined =
    files.find((f) => f.path === selectedPath) ?? files[0];

  const handleCopy = async () => {
    if (!activeFile) return;
    try {
      await navigator.clipboard.writeText(activeFile.content);
      setCopiedPath(activeFile.path);
      window.setTimeout(() => setCopiedPath(null), 1800);
    } catch {
      // Clipboard blocked in restricted context
    }
  };

  if (loading) {
    return (
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-10 flex items-center justify-center gap-2 text-sm text-slate-400">
        <Loader2 className="w-4 h-4 animate-spin" />
        Loading project files...
      </div>
    );
  }

  if (error || !activeFile) {
    return (
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-8 text-center text-sm text-slate-400">
        {error || 'No project files available.'}
      </div>
    );
  }

  const lineCount = activeFile.content.split('\n').length;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
      <div className="lg:col-span-4 bg-slate-900 border border-slate-800 rounded-xl overflow-hidden">
        <div className="p-3 border-b border-slate-800">
          <div className="relative">
            <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter project files..."
              className="w-full bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg pl-9 pr-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none"
            />
          </div>
        </div>

        <div className="max-h-[580px] overflow-y-auto divide-y divide-slate-800/60">
          {filteredFiles.length === 0 ? (
            <div className="p-6 text-center text-xs text-slate-400">
              No files match "{query}".
            </div>
          ) : (
            filteredFiles.map((file) => {
              const isSelected = file.path === activeFile.path;
              return (
                <button
                  key={file.path}
                  type="button"
                  onClick={() => setSelectedPath(file.path)}
                  className={`w-full text-left px-4 py-3 transition-colors flex items-start gap-2.5 ${
                    isSelected
                      ? 'bg-sky-500/10 text-sky-300'
                      : 'hover:bg-slate-800/60 text-slate-300'
                  }`}
                >
                  <FileCode2 className="w-4 h-4 mt-0.5 shrink-0 opacity-80" />
                  <div className="min-w-0">
                    <div className="text-xs font-mono font-medium truncate">
                      {file.path}
                    </div>
                    <div className="text-xs text-slate-400 line-clamp-1 mt-0.5">
                      {file.summary}
                    </div>
                  </div>
                </button>
              );
            })
          )}
        </div>
      </div>

      <div className="lg:col-span-8 bg-slate-900 border border-slate-800 rounded-xl overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-800 flex items-center justify-between gap-4">
          <div className="min-w-0">
            <h3 className="text-sm font-mono font-semibold text-slate-100 truncate">
              {activeFile.path}
            </h3>
            <p className="text-xs text-slate-400 mt-0.5 truncate">
              {activeFile.summary} · {lineCount} lines
            </p>
          </div>
          <button
            type="button"
            onClick={() => void handleCopy()}
            className="px-3.5 py-2 text-xs font-medium rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-100 transition-colors flex items-center gap-1.5 whitespace-nowrap shrink-0"
          >
            {copiedPath === activeFile.path ? (
              <>
                <Check className="w-3.5 h-3.5 text-emerald-400" />
                Copied
              </>
            ) : (
              <>
                <Copy className="w-3.5 h-3.5" />
                Copy File
              </>
            )}
          </button>
        </div>

        <pre className="p-4 overflow-x-auto max-h-[580px] overflow-y-auto text-xs leading-relaxed font-mono text-slate-200 bg-slate-950/70">
          <code>{activeFile.content}</code>
        </pre>
      </div>
    </div>
  );
}
