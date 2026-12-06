import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/hooks/api';
import type { ProfileSection } from '@/hooks/api';
import { ProfileImport } from './ProfileImport';
import { TagsInput } from '../TagsInput';
import { DISTANCE_ANCHOR_LABEL } from '@/lib/jobs';

function Field({
  label,
  value,
  onCommit,
  multiline = false,
}: {
  label: string;
  value: string;
  onCommit: (next: string) => void;
  multiline?: boolean;
}) {
  const [draft, setDraft] = useState(value);
  // `useState(value)` seeds the draft once and never looks at `value` again,
  // so a value that arrives *after* the first render never reaches the input.
  // That is the normal case here, not an edge one: the persisted query cache
  // paints immediately on reload and the real profile lands on the refetch a
  // moment later, so a saved setting rendered as blank and stayed blank. The
  // silent half was worse — blurring a stale draft commits it, writing the
  // stale value back over the real one.
  //
  // Resynchronised during render rather than in an effect: React re-runs the
  // component immediately on this `setState`, so the input never paints the
  // stale value, and an in-progress edit survives because the reset is gated
  // on `value` itself changing, not on every render.
  const [lastValue, setLastValue] = useState(value);
  if (value !== lastValue) {
    setLastValue(value);
    setDraft(value);
  }
  const Tag = multiline ? 'textarea' : 'input';

  return (
    <label className="block">
      <span className="block text-xs text-[var(--color-text-muted)] mb-1">
        {label}
      </span>
      <Tag
        value={draft}
        rows={multiline ? 3 : undefined}
        onChange={(
          e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>
        ) => setDraft(e.target.value)}
        onBlur={() => draft !== value && onCommit(draft)}
        className="w-full min-h-[44px] p-2 rounded bg-[var(--color-bg)] border border-white/10 text-sm text-[var(--color-text)]"
      />
    </label>
  );
}

function AddRow({
  placeholder,
  onAdd,
}: {
  placeholder: string;
  onAdd: (value: string) => void;
}) {
  const [value, setValue] = useState('');
  const commit = () => {
    const trimmed = value.trim();
    if (!trimmed) return;
    onAdd(trimmed);
    setValue('');
  };

  return (
    <div className="flex gap-2">
      <input
        value={value}
        onChange={e => setValue(e.target.value)}
        onKeyDown={e => e.key === 'Enter' && commit()}
        placeholder={placeholder}
        className="flex-1 min-h-[44px] p-2 rounded bg-[var(--color-bg)] border border-white/10 text-sm text-[var(--color-text)]"
      />
      <button
        type="button"
        onClick={commit}
        className="min-h-[44px] px-4 rounded text-sm border border-white/20 bg-white/5 hover:bg-white/10"
      >
        Add
      </button>
    </div>
  );
}

/**
 * The master profile. Everything tailoring is allowed to draw on lives here,
 * and nothing it produces can go beyond it — bullets in particular, which the
 * model may reorder and reword but never add to.
 */
export function ProfileEditor() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ['jobs', 'profile'],
    queryFn: api.jobs.profile.get,
  });
  const anchor = useQuery({
    queryKey: ['jobs', 'distanceAnchor'],
    queryFn: api.jobs.distanceAnchor,
    staleTime: 5 * 60_000,
  });

  // Every profile mutation funnels through here, so this is also where the
  // feed gets re-ranked: the match score is computed against the profile, and
  // a score from last week's skills list is worse than no score. Fire and
  // forget — it is pure string work server-side, and a failure costs a stale
  // ordering rather than the edit the user just made.
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['jobs', 'profile'] });
    api.jobs
      .rescore()
      .then(() => queryClient.invalidateQueries({ queryKey: ['jobs', 'feed'] }))
      .catch(() => {});
  };

  const patchContact = useMutation({
    mutationFn: (patch: Record<string, unknown>) =>
      api.jobs.profile.update(patch),
    onSuccess: invalidate,
  });

  const createChild = useMutation({
    mutationFn: ({
      kind,
      body,
    }: {
      kind: ProfileSection;
      body: Record<string, unknown>;
    }) => api.jobs.profile.create(kind, body),
    onSuccess: invalidate,
  });

  const updateChild = useMutation({
    mutationFn: ({
      kind,
      id,
      body,
    }: {
      kind: ProfileSection;
      id: string;
      body: Record<string, unknown>;
    }) => api.jobs.profile.update_(kind, id, body),
    onSuccess: invalidate,
  });

  const removeChild = useMutation({
    mutationFn: ({ kind, id }: { kind: ProfileSection; id: string }) =>
      api.jobs.profile.remove(kind, id),
    onSuccess: invalidate,
  });

  if (isLoading || !data) {
    return (
      <div className="flex-1 flex items-center justify-center text-[var(--color-text-muted)]">
        Loading…
      </div>
    );
  }

  const { profile, roles, skills, education, answers } = data;
  // Persisted React Query data can outlive backend schema additions. Keep the
  // editor usable while an older cached profile is being refreshed.
  const links = Array.isArray(profile.links) ? profile.links : [];
  const companyBlacklist = Array.isArray(profile.companyBlacklist)
    ? profile.companyBlacklist
    : [];

  return (
    <div className="flex-1 overflow-y-auto min-w-0 space-y-6 pb-8">
      {/* First, because on an empty profile it is the only thing worth doing:
          nothing else in the tab works until there are bullets to tailor from
          and skills to score postings against. */}
      <ProfileImport onImported={invalidate} />

      <section className="space-y-3">
        <h3 className="text-sm font-semibold text-[var(--color-text)]">
          Contact
        </h3>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field
            label="Full name"
            value={profile.fullName}
            onCommit={v => patchContact.mutate({ fullName: v })}
          />
          <Field
            label="Email"
            value={profile.email}
            onCommit={v => patchContact.mutate({ email: v })}
          />
          <Field
            label="Phone"
            value={profile.phone}
            onCommit={v => patchContact.mutate({ phone: v })}
          />
          <Field
            label="Location"
            value={profile.location}
            onCommit={v => patchContact.mutate({ location: v })}
          />
        </div>
        <p className="text-xs text-[var(--color-text-muted)]">
          Address, for the forms that ask for it in parts.
        </p>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field
            label="Street address"
            value={profile.streetAddress ?? ''}
            onCommit={v => patchContact.mutate({ streetAddress: v })}
          />
          <Field
            label="City"
            value={profile.city ?? ''}
            onCommit={v => patchContact.mutate({ city: v })}
          />
          <Field
            label="Province or state"
            value={profile.region ?? ''}
            onCommit={v => patchContact.mutate({ region: v })}
          />
          <Field
            label="Postal code"
            value={profile.postalCode ?? ''}
            onCommit={v => patchContact.mutate({ postalCode: v })}
          />
          <Field
            label="Country"
            value={profile.country ?? ''}
            onCommit={v => patchContact.mutate({ country: v })}
          />
        </div>
        <Field
          label="Headline"
          value={profile.headline}
          onCommit={v => patchContact.mutate({ headline: v })}
        />
        <Field
          label="Default summary"
          value={profile.summary}
          multiline
          onCommit={v => patchContact.mutate({ summary: v })}
        />
        <div>
          <p className="text-xs text-[var(--color-text-muted)] mb-1">Links</p>
          <div className="space-y-1 mb-2">
            {links.map((link, i) => (
              <div key={`${link.url}-${i}`} className="flex items-center gap-2">
                <span className="text-sm text-[var(--color-text)] truncate">
                  {link.label}: {link.url}
                </span>
                <button
                  type="button"
                  onClick={() =>
                    patchContact.mutate({
                      links: links.filter((_, j) => j !== i),
                    })
                  }
                  className="text-xs text-[var(--color-text-muted)] hover:text-red-400"
                >
                  Remove
                </button>
              </div>
            ))}
          </div>
          <AddRow
            placeholder="GitHub https://github.com/you"
            onAdd={value => {
              const [label, ...rest] = value.split(' ');
              patchContact.mutate({
                links: [...links, { label, url: rest.join(' ') || label }],
              });
            }}
          />
        </div>
      </section>

      <section className="space-y-3">
        <div>
          <h3 className="text-sm font-semibold text-[var(--color-text)]">
            Job preferences
          </h3>
          <p className="text-xs text-[var(--color-text-muted)]">
            Hard gates filter before AI. Soft preferences only add a warning.
            Companies from completed roles are excluded automatically. A commute
            radius keeps fully-remote roles and anything whose location cannot
            be read &mdash; only postings known to be further are filtered, and
            they stay listed under &ldquo;Filtered out&rdquo;.
          </p>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block">
            <span className="block text-xs text-[var(--color-text-muted)] mb-1">
              Explicit company blacklist (comma-separated)
            </span>
            <TagsInput
              value={companyBlacklist}
              onChange={tags => patchContact.mutate({ companyBlacklist: tags })}
              className="w-full min-h-[44px] p-2 rounded bg-[var(--color-bg)] border border-white/10 text-sm text-[var(--color-text)]"
            />
          </label>
          <Field
            label="Preferred salary floor"
            value={profile.softSalaryFloor?.toString() ?? ''}
            onCommit={v =>
              patchContact.mutate({ softSalaryFloor: v ? Number(v) : null })
            }
          />
          <Field
            label={`Max commute (km from ${anchor.data?.label ?? DISTANCE_ANCHOR_LABEL})`}
            value={profile.maxDistanceKm?.toString() ?? ''}
            onCommit={v =>
              patchContact.mutate({ maxDistanceKm: v ? Number(v) : null })
            }
          />
          <Field
            label="Max posting age (days)"
            value={profile.maxPostingAgeDays?.toString() ?? ''}
            onCommit={v =>
              patchContact.mutate({ maxPostingAgeDays: v ? Number(v) : null })
            }
          />
          <Field
            label="Soft preferences (comma-separated)"
            value={profile.softPreferences}
            onCommit={v => patchContact.mutate({ softPreferences: v })}
          />
        </div>
        <div className="flex flex-wrap gap-4 text-sm">
          <label className="flex items-center gap-2 min-h-[44px]">
            <input
              type="checkbox"
              checked={profile.avoidClearanceRoles}
              onChange={e =>
                patchContact.mutate({ avoidClearanceRoles: e.target.checked })
              }
            />
            Exclude clearance-required roles
          </label>
        </div>
      </section>

      <section className="space-y-3">
        <div>
          <h3 className="text-sm font-semibold text-[var(--color-text)]">
            Screening defaults
          </h3>
          <p className="text-xs text-[var(--color-text-muted)]">
            Reused verbatim for common application questions, without a model
            call.
          </p>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          {(
            [
              ['Work authorization', 'workAuthorization'],
              ['Salary expectation', 'salaryExpectation'],
              ['Notice period', 'noticePeriod'],
              ['Availability date', 'availabilityDate'],
              ['Relocation willingness', 'relocationWillingness'],
              ['Security clearance', 'securityClearance'],
            ] as const
          ).map(([label, key]) => (
            <Field
              key={key}
              label={label}
              value={profile[key]}
              onCommit={v => patchContact.mutate({ [key]: v })}
            />
          ))}
        </div>
        <Field
          label="Self-identification / EEO answers"
          value={profile.eeoAnswers}
          multiline
          onCommit={v => patchContact.mutate({ eeoAnswers: v })}
        />
      </section>

      <section className="space-y-3">
        <h3 className="text-sm font-semibold text-[var(--color-text)]">
          Experience
        </h3>
        <p className="text-xs text-[var(--color-text-muted)]">
          Each bullet is one accomplishment. Tailoring picks from these and may
          reword them for a posting, but can never add one that is not here.
        </p>
        {roles.map(role => (
          <div
            key={role.id}
            className="rounded-lg border border-white/10 bg-[var(--color-surface)] p-3 space-y-2"
          >
            <div className="grid gap-2 sm:grid-cols-2">
              <Field
                label="Title"
                value={role.title}
                onCommit={v =>
                  updateChild.mutate({
                    kind: 'roles',
                    id: role.id,
                    body: { title: v },
                  })
                }
              />
              <Field
                label="Company"
                value={role.company}
                onCommit={v =>
                  updateChild.mutate({
                    kind: 'roles',
                    id: role.id,
                    body: { company: v },
                  })
                }
              />
              <Field
                label="From"
                value={role.startLabel}
                onCommit={v =>
                  updateChild.mutate({
                    kind: 'roles',
                    id: role.id,
                    body: { startLabel: v },
                  })
                }
              />
              <Field
                label="To"
                value={role.endLabel}
                onCommit={v =>
                  updateChild.mutate({
                    kind: 'roles',
                    id: role.id,
                    body: { endLabel: v },
                  })
                }
              />
            </div>

            <ul className="space-y-1">
              {role.bullets.map(bullet => (
                <li key={bullet.id} className="flex items-start gap-2">
                  <span className="text-[var(--color-text-muted)]">•</span>
                  <span className="flex-1 text-sm text-[var(--color-text)]">
                    {bullet.text}
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      removeChild.mutate({ kind: 'bullets', id: bullet.id })
                    }
                    className="text-xs text-[var(--color-text-muted)] hover:text-red-400"
                  >
                    ×
                  </button>
                </li>
              ))}
            </ul>

            <AddRow
              placeholder="Add an accomplishment…"
              onAdd={text =>
                createChild.mutate({
                  kind: 'bullets',
                  body: { roleId: role.id, text, ord: role.bullets.length },
                })
              }
            />

            <button
              type="button"
              onClick={() => removeChild.mutate({ kind: 'roles', id: role.id })}
              className="text-xs text-[var(--color-text-muted)] hover:text-red-400"
            >
              Delete this role
            </button>
          </div>
        ))}
        <AddRow
          placeholder="Add a role (job title)…"
          onAdd={title =>
            createChild.mutate({
              kind: 'roles',
              body: { title, ord: roles.length },
            })
          }
        />
      </section>

      <section className="space-y-2">
        <h3 className="text-sm font-semibold text-[var(--color-text)]">
          Skills
        </h3>
        <p className="text-xs text-[var(--color-text-muted)]">
          These also widen the keyword scanner: list a technology once and every
          future posting is checked for it.
        </p>
        <div className="flex flex-wrap gap-1">
          {skills.map(skill => (
            <span
              key={skill.id}
              className="text-xs px-2 py-1 rounded border border-white/20 text-[var(--color-text)]"
            >
              {skill.name}
              <button
                type="button"
                onClick={() =>
                  removeChild.mutate({ kind: 'skills', id: skill.id })
                }
                className="ml-1 text-[var(--color-text-muted)] hover:text-red-400"
              >
                ×
              </button>
            </span>
          ))}
        </div>
        <AddRow
          placeholder="Add a skill…"
          onAdd={name =>
            createChild.mutate({
              kind: 'skills',
              body: { name, ord: skills.length },
            })
          }
        />
      </section>

      <section className="space-y-2">
        <h3 className="text-sm font-semibold text-[var(--color-text)]">
          Education
        </h3>
        <div className="space-y-1">
          {education.map(entry => (
            <div key={entry.id} className="flex items-center gap-2">
              <span className="flex-1 text-sm text-[var(--color-text)]">
                {entry.institution} — {entry.credential}
              </span>
              <button
                type="button"
                onClick={() =>
                  removeChild.mutate({ kind: 'education', id: entry.id })
                }
                className="text-xs text-[var(--color-text-muted)] hover:text-red-400"
              >
                ×
              </button>
            </div>
          ))}
        </div>
        <AddRow
          placeholder="Institution — credential"
          onAdd={value => {
            const [institution, ...rest] = value.split('—');
            createChild.mutate({
              kind: 'education',
              body: {
                institution: institution.trim(),
                credential: rest.join('—').trim(),
                ord: education.length,
              },
            });
          }}
        />
      </section>

      <section className="space-y-2">
        <h3 className="text-sm font-semibold text-[var(--color-text)]">
          Saved answers
        </h3>
        <p className="text-xs text-[var(--color-text-muted)]">
          The standard questions every portal asks. Answered from here with no
          model call at all — this is what makes the second tap instant.
        </p>
        <div className="space-y-2">
          {answers.map(entry => (
            <div
              key={entry.id}
              className="rounded-lg border border-white/10 bg-[var(--color-surface)] p-2"
            >
              <div className="flex items-start justify-between gap-2">
                <p className="text-sm font-medium text-[var(--color-text)]">
                  {entry.question}
                </p>
                <button
                  type="button"
                  onClick={() =>
                    removeChild.mutate({ kind: 'answers', id: entry.id })
                  }
                  className="text-xs text-[var(--color-text-muted)] hover:text-red-400"
                >
                  ×
                </button>
              </div>
              <Field
                label="Answer"
                value={entry.answer}
                multiline
                onCommit={v =>
                  updateChild.mutate({
                    kind: 'answers',
                    id: entry.id,
                    body: { answer: v },
                  })
                }
              />
            </div>
          ))}
        </div>
        <AddRow
          placeholder="Add a question you keep being asked…"
          onAdd={question =>
            createChild.mutate({
              kind: 'answers',
              body: { question, answer: '', ord: answers.length },
            })
          }
        />
      </section>
    </div>
  );
}
