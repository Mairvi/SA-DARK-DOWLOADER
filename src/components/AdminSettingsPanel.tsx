import { useEffect, useState } from 'react';
import { Check, Loader2, Pencil, Plus, Trash2, X } from 'lucide-react';

interface RequiredGroup {
  id: number;
  title: string;
  invite_link: string;
  chat_id: string | null;
  enabled: boolean;
  sort_order: number;
  created_at: string;
}

interface BotSettings {
  bot_name: string;
  developer_username: string;
  support_contact: string;
  welcome_message: string;
  force_join_enabled: boolean;
  required_group_count: number;
  force_join_message: string;
  maintenance_mode: boolean;
}

interface AdminConfigResponse {
  ok: boolean;
  data?: {
    settings: BotSettings;
    groups: RequiredGroup[];
  };
  error?: string;
}

export default function AdminSettingsPanel() {
  const [loading, setLoading] = useState(true);
  const [savingSettings, setSavingSettings] = useState(false);
  const [groupBusy, setGroupBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  const [settings, setSettings] = useState<BotSettings>({
    bot_name: 'SA DARK DOWNLOADER',
    developer_username: '@sahilmairvi',
    support_contact: '@sahilmairvi',
    welcome_message: '',
    force_join_enabled: true,
    required_group_count: 0,
    force_join_message: '',
    maintenance_mode: false,
  });

  const [groups, setGroups] = useState<RequiredGroup[]>([]);
  const [newTitle, setNewTitle] = useState('');
  const [newLink, setNewLink] = useState('');
  const [newChatId, setNewChatId] = useState('');

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editTitle, setEditTitle] = useState('');
  const [editLink, setEditLink] = useState('');
  const [editChatId, setEditChatId] = useState('');

  const showMessage = (type: 'ok' | 'err', text: string) => {
    setFeedback({ type, text });
    window.setTimeout(() => setFeedback(null), 3500);
  };

  const fetchConfig = async () => {
    setLoading(true);
    try {
      const resp = await fetch('/api/admin/config');
      const json = (await resp.json()) as AdminConfigResponse;
      if (json.ok && json.data) {
        setSettings(json.data.settings);
        setGroups(json.data.groups);
      } else {
        showMessage('err', json.error || 'Failed to load admin configuration.');
      }
    } catch {
      showMessage('err', 'Network error loading admin settings.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void fetchConfig();
  }, []);

  const handleSaveSettings = async (patch?: Partial<BotSettings>) => {
    setSavingSettings(true);
    const payload = patch ? { ...settings, ...patch } : settings;
    try {
      const resp = await fetch('/api/admin/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const json = (await resp.json()) as AdminConfigResponse;
      if (json.ok && json.data) {
        setSettings(json.data.settings);
        setGroups(json.data.groups);
        showMessage('ok', 'Bot settings saved live to SQLite. Changes apply immediately in Telegram.');
      } else {
        showMessage('err', json.error || 'Could not save settings.');
      }
    } catch {
      showMessage('err', 'Network error saving settings.');
    } finally {
      setSavingSettings(false);
    }
  };

  const handleAddGroup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newLink.trim()) {
      showMessage('err', 'Please enter a Telegram group/channel link or @username.');
      return;
    }
    setGroupBusy(true);
    try {
      const resp = await fetch('/api/admin/groups', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: newTitle.trim() || 'Required Group',
          invite_link: newLink.trim(),
          chat_id: newChatId.trim() || undefined,
          enabled: true,
        }),
      });
      const json = (await resp.json()) as { ok: boolean; data?: RequiredGroup; error?: string };
      if (json.ok && json.data) {
        setGroups((prev) => [...prev, json.data!]);
        setNewTitle('');
        setNewLink('');
        setNewChatId('');
        showMessage('ok', `Added "${json.data.title}" to required groups.`);
      } else {
        showMessage('err', json.error || 'Failed to add group.');
      }
    } catch {
      showMessage('err', 'Network error adding group.');
    } finally {
      setGroupBusy(false);
    }
  };

  const startEdit = (grp: RequiredGroup) => {
    setEditingId(grp.id);
    setEditTitle(grp.title);
    setEditLink(grp.invite_link);
    setEditChatId(grp.chat_id || '');
  };

  const handleSaveEdit = async (id: number) => {
    setGroupBusy(true);
    try {
      const resp = await fetch(`/api/admin/groups/${id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: editTitle.trim(),
          invite_link: editLink.trim(),
          chat_id: editChatId.trim(),
        }),
      });
      const json = (await resp.json()) as { ok: boolean; data?: RequiredGroup; error?: string };
      if (json.ok && json.data) {
        setGroups((prev) => prev.map((g) => (g.id === id ? json.data! : g)));
        setEditingId(null);
        showMessage('ok', `Updated "${json.data.title}".`);
      } else {
        showMessage('err', json.error || 'Failed to update group.');
      }
    } catch {
      showMessage('err', 'Network error updating group.');
    } finally {
      setGroupBusy(false);
    }
  };

  const handleToggleGroup = async (grp: RequiredGroup) => {
    setGroupBusy(true);
    try {
      const resp = await fetch(`/api/admin/groups/${grp.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !grp.enabled }),
      });
      const json = (await resp.json()) as { ok: boolean; data?: RequiredGroup; error?: string };
      if (json.ok && json.data) {
        setGroups((prev) => prev.map((g) => (g.id === grp.id ? json.data! : g)));
      }
    } finally {
      setGroupBusy(false);
    }
  };

  const handleDeleteGroup = async (grp: RequiredGroup) => {
    setGroupBusy(true);
    try {
      const resp = await fetch(`/api/admin/groups/${grp.id}`, { method: 'DELETE' });
      const json = (await resp.json()) as { ok: boolean; error?: string };
      if (json.ok) {
        setGroups((prev) => prev.filter((g) => g.id !== grp.id));
        showMessage('ok', `Deleted "${grp.title}".`);
      } else {
        showMessage('err', json.error || 'Could not delete group.');
      }
    } finally {
      setGroupBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-10 flex items-center justify-center gap-2 text-sm text-slate-400">
        <Loader2 className="w-4 h-4 animate-spin" />
        Loading live bot settings...
      </div>
    );
  }

  const activeGroupsCount = groups.filter((g) => g.enabled).length;

  return (
    <div className="space-y-6">
      {feedback && (
        <div
          className={`px-4 py-3 rounded-lg border text-xs font-medium ${
            feedback.type === 'ok'
              ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
              : 'bg-rose-500/10 border-rose-500/40 text-rose-300'
          }`}
        >
          {feedback.text}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* Required Groups Manager */}
        <div className="lg:col-span-7 bg-slate-900 border border-slate-800 rounded-xl overflow-hidden">
          <div className="px-5 py-4 border-b border-slate-800 flex flex-wrap items-center justify-between gap-4">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Required Groups to Unlock Bot
              </h2>
              <p className="text-xs text-slate-400 mt-0.5">
                Editable directly on Telegram via <span className="font-mono">/admin</span> only · {activeGroupsCount} active
              </p>
            </div>
            <button
              type="button"
              disabled={savingSettings}
              onClick={() => void handleSaveSettings({ force_join_enabled: !settings.force_join_enabled })}
              className={`px-3.5 py-2 text-xs font-semibold rounded-lg border transition-colors whitespace-nowrap shrink-0 ${
                settings.force_join_enabled
                  ? 'bg-sky-500/15 border-sky-500/50 text-sky-300 hover:bg-sky-500/25'
                  : 'bg-slate-800 border-slate-700 text-slate-300 hover:text-white'
              }`}
            >
              {settings.force_join_enabled ? 'Lock Gate: ON' : 'Lock Gate: OFF'}
            </button>
          </div>

          <div className="p-5 space-y-5">
            <div className="space-y-3 pb-4 border-b border-slate-800">
              <div className="flex flex-col sm:flex-row sm:items-end gap-3">
                <div className="flex-1">
                  <label className="block text-xs font-medium text-slate-300 mb-1.5">
                    How Many Groups Must Users Join? (0 = ALL Active Groups)
                  </label>
                  <div className="flex flex-wrap items-center gap-2">
                    {[
                      { label: 'ALL', value: 0 },
                      { label: '1', value: 1 },
                      { label: '2', value: 2 },
                      { label: '3', value: 3 },
                    ].map((preset) => (
                      <button
                        key={preset.value}
                        type="button"
                        disabled={savingSettings}
                        onClick={() => void handleSaveSettings({ required_group_count: preset.value })}
                        className={`px-3 py-2 text-xs font-mono font-semibold rounded-lg border transition-colors ${
                          settings.required_group_count === preset.value
                            ? 'bg-sky-500/20 border-sky-500 text-sky-300'
                            : 'bg-slate-950 border-slate-800 text-slate-300 hover:border-slate-600'
                        }`}
                      >
                        {preset.label}
                      </button>
                    ))}
                    <input
                      type="number"
                      min={0}
                      max={50}
                      value={settings.required_group_count}
                      onChange={(e) =>
                        setSettings((prev) => ({
                          ...prev,
                          required_group_count: Math.max(0, Number(e.target.value) || 0),
                        }))
                      }
                      aria-label="Custom required group count"
                      className="w-24 bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3 py-2 text-xs font-mono text-slate-100 focus:outline-none tabular-nums"
                    />
                  </div>
                </div>
                <button
                  type="button"
                  disabled={savingSettings}
                  onClick={() => void handleSaveSettings({ required_group_count: settings.required_group_count })}
                  className="px-4 py-2 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-100 transition-colors whitespace-nowrap shrink-0"
                >
                  Save Count
                </button>
              </div>
            </div>

            <form onSubmit={(e) => void handleAddGroup(e)} className="space-y-3 pb-5 border-b border-slate-800">
              <div className="text-xs font-semibold text-slate-200">Add New Required Group / Channel</div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <input
                  type="text"
                  value={newTitle}
                  onChange={(e) => setNewTitle(e.target.value)}
                  placeholder="Title (e.g. Official Group)"
                  className="bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none"
                />
                <input
                  type="text"
                  value={newLink}
                  onChange={(e) => setNewLink(e.target.value)}
                  placeholder="https://t.me/group or @group"
                  className="bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3 py-2 text-xs font-mono text-slate-100 placeholder:text-slate-500 focus:outline-none"
                />
                <input
                  type="text"
                  value={newChatId}
                  onChange={(e) => setNewChatId(e.target.value)}
                  placeholder="Chat ID (optional for public)"
                  className="bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3 py-2 text-xs font-mono text-slate-100 placeholder:text-slate-500 focus:outline-none"
                />
              </div>
              <div className="flex items-center justify-between gap-4">
                <p className="text-xs text-slate-400">
                  Promote the bot to Admin in each group so Telegram allows membership verification.
                </p>
                <button
                  type="submit"
                  disabled={groupBusy}
                  className="px-4 py-2 text-xs font-semibold rounded-lg bg-sky-500 hover:bg-sky-400 disabled:opacity-60 text-slate-950 transition-colors flex items-center gap-1.5 whitespace-nowrap shrink-0"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Add Group
                </button>
              </div>
            </form>

            {groups.length === 0 ? (
              <div className="py-6 text-center text-xs text-slate-400">
                No required groups added yet. Once you add a group above (or via <span className="font-mono">/admin</span> in Telegram), non-admin users must join and tap Verify to unlock the downloader bot.
              </div>
            ) : (
              <div className="divide-y divide-slate-800">
                {groups.map((grp) => (
                  <div key={grp.id} className="py-3.5 space-y-2.5">
                    {editingId === grp.id ? (
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                        <input
                          type="text"
                          value={editTitle}
                          onChange={(e) => setEditTitle(e.target.value)}
                          placeholder="Title"
                          className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100 focus:outline-none"
                        />
                        <input
                          type="text"
                          value={editLink}
                          onChange={(e) => setEditLink(e.target.value)}
                          placeholder="Invite link"
                          className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-xs font-mono text-slate-100 focus:outline-none"
                        />
                        <input
                          type="text"
                          value={editChatId}
                          onChange={(e) => setEditChatId(e.target.value)}
                          placeholder="Chat ID (@name or -100...)"
                          className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-xs font-mono text-slate-100 focus:outline-none"
                        />
                        <div className="sm:col-span-3 flex items-center justify-end gap-2">
                          <button
                            type="button"
                            disabled={groupBusy}
                            onClick={() => void handleSaveEdit(grp.id)}
                            className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-sky-500 text-slate-950 flex items-center gap-1"
                          >
                            <Check className="w-3.5 h-3.5" /> Save
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditingId(null)}
                            className="px-3 py-1.5 text-xs font-medium rounded-lg bg-slate-800 text-slate-300 flex items-center gap-1"
                          >
                            <X className="w-3.5 h-3.5" /> Cancel
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                        <div className="min-w-0">
                          <div className="text-sm font-medium text-slate-100 truncate">
                            {grp.title}
                          </div>
                          <div className="text-xs font-mono text-slate-400 truncate mt-0.5">
                            {grp.invite_link} · {grp.chat_id || 'No Chat ID set'} · {grp.enabled ? 'Active' : 'Disabled'}
                          </div>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <button
                            type="button"
                            disabled={groupBusy}
                            onClick={() => void handleToggleGroup(grp)}
                            className="px-2.5 py-1.5 text-xs font-medium rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 transition-colors"
                          >
                            {grp.enabled ? 'Disable' : 'Enable'}
                          </button>
                          <button
                            type="button"
                            onClick={() => startEdit(grp)}
                            className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-300 hover:text-white transition-colors"
                            aria-label="Edit group"
                          >
                            <Pencil className="w-3.5 h-3.5" />
                          </button>
                          <button
                            type="button"
                            disabled={groupBusy}
                            onClick={() => void handleDeleteGroup(grp)}
                            className="p-1.5 rounded-lg bg-slate-800 hover:bg-rose-500/20 border border-slate-700 text-slate-300 hover:text-rose-300 transition-colors"
                            aria-label="Delete group"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Live Bot Branding & Support Settings */}
        <div className="lg:col-span-5 bg-slate-900 border border-slate-800 rounded-xl overflow-hidden">
          <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between gap-4">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">Bot Identity &amp; Messages</h2>
              <p className="text-xs text-slate-400 mt-0.5">
                Syncs immediately with Telegram <span className="font-mono">/admin</span>
              </p>
            </div>
            <button
              type="button"
              disabled={savingSettings}
              onClick={() => void handleSaveSettings({ maintenance_mode: !settings.maintenance_mode })}
              className={`px-3 py-1.5 text-xs font-semibold rounded-lg border transition-colors whitespace-nowrap shrink-0 ${
                settings.maintenance_mode
                  ? 'bg-amber-500/15 border-amber-500/50 text-amber-300'
                  : 'bg-slate-800 border-slate-700 text-slate-300 hover:text-white'
              }`}
            >
              {settings.maintenance_mode ? 'Maintenance: ON' : 'Maintenance: OFF'}
            </button>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void handleSaveSettings();
            }}
            className="p-5 space-y-4"
          >
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1.5">Bot Name</label>
              <input
                type="text"
                value={settings.bot_name}
                onChange={(e) => setSettings((prev) => ({ ...prev, bot_name: e.target.value }))}
                className="w-full bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3 py-2 text-xs text-slate-100 focus:outline-none"
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1.5">
                  Support Username
                </label>
                <input
                  type="text"
                  value={settings.support_contact}
                  onChange={(e) =>
                    setSettings((prev) => ({ ...prev, support_contact: e.target.value }))
                  }
                  className="w-full bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3 py-2 text-xs font-mono text-slate-100 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1.5">
                  Developer Username
                </label>
                <input
                  type="text"
                  value={settings.developer_username}
                  onChange={(e) =>
                    setSettings((prev) => ({ ...prev, developer_username: e.target.value }))
                  }
                  className="w-full bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3 py-2 text-xs font-mono text-slate-100 focus:outline-none"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1.5">
                Welcome Message (/start)
              </label>
              <textarea
                rows={4}
                value={settings.welcome_message}
                onChange={(e) =>
                  setSettings((prev) => ({ ...prev, welcome_message: e.target.value }))
                }
                className="w-full bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3 py-2 text-xs text-slate-100 focus:outline-none resize-y"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1.5">
                Join-Lock Message (Shown Before Unlock)
              </label>
              <textarea
                rows={3}
                value={settings.force_join_message}
                onChange={(e) =>
                  setSettings((prev) => ({ ...prev, force_join_message: e.target.value }))
                }
                className="w-full bg-slate-950 border border-slate-800 focus:border-sky-500 rounded-lg px-3 py-2 text-xs text-slate-100 focus:outline-none resize-y"
              />
            </div>

            <button
              type="submit"
              disabled={savingSettings}
              className="w-full py-2.5 text-xs font-semibold rounded-lg bg-sky-500 hover:bg-sky-400 disabled:opacity-60 text-slate-950 transition-colors flex items-center justify-center gap-1.5"
            >
              {savingSettings && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              Save All Bot Settings
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
