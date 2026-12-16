import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, type AwaySettings, type AwayStatus } from '../../hooks/api';
import { CollapsibleSection } from '../CollapsibleSection';
import {
  parseMinutes,
  presenceSummary,
  profileSummary,
} from '@/lib/awayProfile';

const POLL_MS = 15_000;

const MODE_HELP: Record<AwaySettings['mode'], string> = {
  auto: 'Switch by itself when your phone has been away from Home long enough, and back when it returns.',
  home: 'Stay on the home profile whatever the phone does.',
  away: 'Stay on the away profile whatever the phone does.',
};

/** The away profile (backend/away/): when the phone has been away from the
 *  saved Home place for a while, the desktop closes Discord, Steam and this
 *  app's window and loads a roomier chat model; coming home reverses both.
 *  The section owns its CollapsibleSection so the status poll can run only
 *  while it is open. */
export function AwayProfileSection() {
  const [open, setOpen] = useState(false);
  return (
    <CollapsibleSection title="Away profile" open={open} onToggle={setOpen}>
      <AwayProfileBody open={open} />
    </CollapsibleSection>
  );
}

function AwayProfileBody({ open }: { open: boolean }) {
  const queryClient = useQueryClient();
  const { data: status } = useQuery({
    queryKey: ['away'],
    queryFn: api.away.get,
    refetchInterval: open ? POLL_MS : false,
  });
  const save = useMutation({
    mutationFn: (changes: Partial<AwaySettings>) => api.away.update(changes),
    onSuccess: (data: AwayStatus) => queryClient.setQueryData(['away'], data),
    // A rejected change leaves the stored settings alone; put the text boxes
    // back to match them (the checkboxes and select read the cache directly).
    onError: () => {
      const stored = queryClient.getQueryData<AwayStatus>(['away'])?.settings;
      if (!stored) return;
      setMinutes(String(stored.afterMinutes));
      setModel(stored.awayModel);
    },
  });
  const [minutes, setMinutes] = useState('');
  const [model, setModel] = useState('');
  const serverMinutes = status?.settings.afterMinutes;
  const serverModel = status?.settings.awayModel;
  // Follow the server: after a save, or a rejected save, the box shows what
  // is actually stored.
  useEffect(() => {
    if (serverMinutes != null) setMinutes(String(serverMinutes));
  }, [serverMinutes]);
  useEffect(() => {
    if (serverModel != null) setModel(serverModel);
  }, [serverModel]);

  if (!status) return <p className="text-sm">Loading…</p>;
  const { settings, state, presence, desktopFeatures } = status;
  const locked = !desktopFeatures || save.isPending;
  const now = Math.floor(Date.now() / 1000);
  const parsed = parseMinutes(minutes);

  const commitMinutes = () => {
    if (parsed == null) {
      setMinutes(String(settings.afterMinutes));
      return;
    }
    if (parsed !== settings.afterMinutes) save.mutate({ afterMinutes: parsed });
  };
  const commitModel = () => {
    const next = model.trim();
    if (next !== settings.awayModel) save.mutate({ awayModel: next });
    else setModel(settings.awayModel);
  };

  return (
    <div className="space-y-3 text-sm">
      {!desktopFeatures && (
        <p
          role="note"
          className="text-xs rounded border border-white/10 px-2 py-1 text-[var(--color-text-muted)]"
        >
          This server is not the desktop, so the away profile is unavailable.
        </p>
      )}
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={settings.enabled}
          disabled={locked}
          onChange={e => save.mutate({ enabled: e.target.checked })}
        />
        Away profile
      </label>
      <p className="text-xs text-[var(--color-text-muted)]">
        When your phone has been away from your saved Home place for a while,
        the desktop closes Discord, Steam and this app's window and switches the
        chat model to a roomier one; coming home reverses both. Switching models
        takes about a minute, and it waits for chat to go quiet first. It reads
        only the phone's location trail from the Journal's location feature.
      </p>

      <label className="block space-y-1">
        <span>Mode</span>
        <select
          aria-label="Mode"
          value={settings.mode}
          disabled={locked}
          onChange={e =>
            save.mutate({ mode: e.target.value as AwaySettings['mode'] })
          }
          className="block bg-[var(--color-bg)] border border-white/10 rounded px-2 py-1"
        >
          <option value="auto">Follow my phone (auto)</option>
          <option value="home">Hold home</option>
          <option value="away">Hold away</option>
        </select>
        <span className="block text-xs text-[var(--color-text-muted)]">
          {MODE_HELP[settings.mode]}
        </span>
      </label>

      <label className="block space-y-1">
        <span>Minutes away before switching</span>
        <input
          type="number"
          min={1}
          max={1440}
          aria-label="Minutes away before switching"
          value={minutes}
          disabled={locked}
          onChange={e => setMinutes(e.target.value)}
          onBlur={commitMinutes}
          className="block w-24 bg-[var(--color-bg)] border border-white/10 rounded px-2 py-1"
        />
      </label>

      <label className="block space-y-1">
        <span>Model while away</span>
        <input
          type="text"
          aria-label="Model while away"
          placeholder="qwen4-away"
          value={model}
          disabled={locked}
          onChange={e => setModel(e.target.value)}
          onBlur={commitModel}
          className="block w-56 bg-[var(--color-bg)] border border-white/10 rounded px-2 py-1"
        />
        <span className="block text-xs text-[var(--color-text-muted)]">
          A model alias from llama/presets.ini. Empty leaves the model alone.
        </span>
      </label>

      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={settings.closeApps}
          disabled={locked}
          onChange={e => save.mutate({ closeApps: e.target.checked })}
        />
        Close Discord, Steam and this app's window while away
      </label>
      <p className="text-xs text-[var(--color-text-muted)]">
        The model changes only if they were closed, and only from the preset it
        is the away version of (qwen4 for qwen4-away): it does not fit on the
        card beside them.
      </p>

      {save.error && (
        <p role="alert" className="text-xs text-red-400">
          {save.error.message}
        </p>
      )}

      <div
        data-testid="away-status"
        className="space-y-1 rounded border border-white/10 p-2"
      >
        <p>Profile now: {profileSummary(state, now)}</p>
        <p>Phone: {presenceSummary(presence)}</p>
        {state.pendingSince != null && (
          <p className="text-xs text-[var(--color-text-muted)]">
            A switch is waiting to happen.
          </p>
        )}
        {state.closedApps.length > 0 && (
          <p>Closed: {state.closedApps.join(', ')}</p>
        )}
        {state.homeModel && <p>Model to restore: {state.homeModel}</p>}
        {state.lastError && (
          <p role="alert" className="text-red-400 font-medium">
            Last error: {state.lastError}
          </p>
        )}
      </div>
    </div>
  );
}
