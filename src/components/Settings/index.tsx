import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../hooks/api';
import { CuratedTagsSection } from '../CuratedTagsSection';
import { RecordingBackfillSection } from './RecordingBackfillSection';
import { ShortcutSettings } from '../ShortcutSettings';
import { STTStatusSection } from './STTStatusSection';
import { ShortcutsSection } from './ShortcutsSection';
import { WeatherSection } from './WeatherSection';
import { PlacesSection } from './PlacesSection';
import { BriefingSection } from './BriefingSection';
import { CoachSection } from './CoachSection';
import { GamingLockSection } from './GamingLockSection';
import { AwayProfileSection } from './AwayProfileSection';
import { ReposSection } from './ReposSection';
import { PrJournalSection } from './PrJournalSection';
import { ResearchSection } from './ResearchSection';
import { VRAMSection } from './VRAMSection';
import { NetworkSection } from './NetworkSection';
import { FanficCookiesSection } from './FanficCookiesSection';
import { EmailSection } from './EmailSection';
import { JobsSection } from './JobsSection';
import { DisplaySection } from './DisplaySection';
import { LlamaConfigSection } from './LlamaConfigSection';
import { MemorySection } from './MemorySection';
import { LifeWikiSection } from './LifeWikiSection';
import { BackupSection } from './BackupSection';
import { FilesSection } from './FilesSection';
import { TorrentSection } from './TorrentSection';
import { KnowledgeSection } from './KnowledgeSection';
import { LogsPanel } from './LogsPanel';
import { CollapsibleSection } from '../CollapsibleSection';
import { LoadingState } from '../LoadStates';
import { InferenceSection } from './InferenceSection';
import { NewspapersSection } from './NewspapersSection';
import { shouldAutoExpand } from '../../lib/backup';

export function Settings() {
  const [activeTab, setActiveTab] = useState<
    'general' | 'tags' | 'shortcuts' | 'logs'
  >('general');

  const { data: settings, isLoading } = useQuery({
    queryKey: ['settings'],
    queryFn: api.settings.get,
  });

  // Same queryKey as BackupSection's own query, so react-query serves both
  // from one request. Only a *broken* backup pops its section open — the whole
  // point of collapsing by default is undone if every group finds a reason.
  const { data: backup } = useQuery({
    queryKey: ['backup', 'status'],
    queryFn: api.backup.status,
  });
  const backupBroken = shouldAutoExpand(backup);

  if (isLoading) {
    return <LoadingState variant="panel" />;
  }

  return (
    <div className="flex-1 overflow-y-auto p-4">
      {/* Above the tabs, not inside a CollapsibleSection: this is app-wide
          state every tab depends on, and it is the one control people open
          Settings specifically to reach. */}
      <InferenceSection />

      <div className="flex items-center gap-4 mb-6">
        <div className="flex gap-1">
          {(['general', 'tags', 'shortcuts', 'logs'] as const).map(tab => (
            <button
              key={tab}
              onClick={() => setActiveTab(tab)}
              className={`px-4 py-1.5 rounded text-sm transition-colors ${
                activeTab === tab
                  ? 'bg-[var(--color-primary)]/20 text-[var(--color-primary)] border border-[var(--color-primary)]/40'
                  : 'text-[var(--color-text-muted)] hover:text-[var(--color-text)]'
              }`}
            >
              {tab === 'general'
                ? 'General'
                : tab === 'tags'
                  ? 'Tags'
                  : tab === 'shortcuts'
                    ? 'Shortcuts'
                    : 'Logs'}
            </button>
          ))}
        </div>
      </div>

      {activeTab === 'tags' ? (
        <CuratedTagsSection />
      ) : activeTab === 'shortcuts' ? (
        <ShortcutSettings />
      ) : activeTab === 'logs' ? (
        <LogsPanel />
      ) : (
        <>
          <CollapsibleSection title="Display">
            <DisplaySection />
          </CollapsibleSection>

          <CollapsibleSection title="Backup" autoExpand={backupBroken}>
            <BackupSection />
          </CollapsibleSection>

          <CollapsibleSection title="Files">
            <FilesSection />
          </CollapsibleSection>

          <CollapsibleSection title="Torrents">
            <TorrentSection />
          </CollapsibleSection>

          <CollapsibleSection title="Newspapers">
            <NewspapersSection />
          </CollapsibleSection>

          <CollapsibleSection title="Knowledge Library">
            <KnowledgeSection />
          </CollapsibleSection>

          <CollapsibleSection title="Model & VRAM">
            <VRAMSection />
          </CollapsibleSection>

          <CollapsibleSection title="llama.cpp Configuration">
            <LlamaConfigSection />
          </CollapsibleSection>

          <CollapsibleSection title="Memory">
            <MemorySection />
          </CollapsibleSection>

          <CollapsibleSection title="What the assistant knows about you">
            <LifeWikiSection />
          </CollapsibleSection>

          <CollapsibleSection title="Recordings">
            <RecordingBackfillSection />
          </CollapsibleSection>

          <CollapsibleSection title="Voice Status">
            <STTStatusSection />
          </CollapsibleSection>

          <CollapsibleSection title="Voice Shortcuts">
            <ShortcutsSection />
          </CollapsibleSection>

          <CollapsibleSection title="Weather">
            <WeatherSection />
          </CollapsibleSection>

          <CollapsibleSection title="Overnight Briefing">
            <BriefingSection />
          </CollapsibleSection>

          <CollapsibleSection title="Coach">
            <CoachSection />
          </CollapsibleSection>

          <CollapsibleSection title="Gaming lock">
            <GamingLockSection />
          </CollapsibleSection>

          <AwayProfileSection />

          <CollapsibleSection title="Saved Places">
            <PlacesSection />
          </CollapsibleSection>

          <CollapsibleSection title="Repositories">
            <ReposSection />
          </CollapsibleSection>

          <CollapsibleSection title="Merged PRs in the Journal">
            <PrJournalSection />
          </CollapsibleSection>

          <CollapsibleSection title="Research Agent">
            <ResearchSection />
          </CollapsibleSection>

          <CollapsibleSection title="Fanfic Site Cookies">
            <FanficCookiesSection />
          </CollapsibleSection>

          <CollapsibleSection title="Email (Gmail)">
            <EmailSection />
          </CollapsibleSection>

          <CollapsibleSection title="Jobs">
            <JobsSection />
          </CollapsibleSection>

          {settings?.networkMode && (
            <CollapsibleSection title="Network Access">
              <NetworkSection />
            </CollapsibleSection>
          )}

          <CollapsibleSection title="About">
            <p className="text-[var(--color-text)]">Lunaschal v0.1.0</p>
            <p className="text-sm text-[var(--color-text-muted)] mt-1">
              A privacy-first, self-hosted personal AI knowledge assistant.
            </p>
          </CollapsibleSection>
        </>
      )}
    </div>
  );
}
