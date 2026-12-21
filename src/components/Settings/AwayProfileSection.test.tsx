// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, fireEvent, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { api, type AwayStatus } from '../../hooks/api';
import { AwayProfileSection } from './AwayProfileSection';

vi.mock('../../hooks/api', () => ({
  api: { away: { get: vi.fn(), update: vi.fn() } },
}));

const nowSec = () => Math.floor(Date.now() / 1000);

const home: AwayStatus = {
  settings: {
    enabled: false,
    mode: 'auto',
    afterMinutes: 30,
    awayModel: 'qwen4-away',
    closeApps: true,
  },
  state: {
    applied: 'home',
    appliedAt: null,
    pendingSince: null,
    homeModel: null,
    closedApps: [],
    lastError: null,
  },
  presence: { state: 'home', reason: 'at Home', at: nowSec() },
  desktopFeatures: true,
};

const away: AwayStatus = {
  ...home,
  settings: { ...home.settings, enabled: true },
  state: {
    applied: 'away',
    appliedAt: nowSec() - 720,
    pendingSince: null,
    homeModel: 'qwen36',
    closedApps: ['discord', 'steam'],
    lastError: null,
  },
  presence: { state: 'away', reason: '2 km from Home', at: nowSec() },
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.away.get).mockResolvedValue(home);
});
afterEach(() => vi.useRealTimers());

function renderSection() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AwayProfileSection />
    </QueryClientProvider>
  );
}

describe('AwayProfileSection', () => {
  it('renders the home state', async () => {
    renderSection();
    const status = await screen.findByTestId('away-status');
    expect(status.textContent).toContain('Profile now: Home');
    expect(status.textContent).toContain('At home (at Home)');
    expect(status.textContent).not.toContain('Closed:');
  });

  it('renders the away state with closed windows and restore model', async () => {
    vi.mocked(api.away.get).mockResolvedValue(away);
    renderSection();
    const status = await screen.findByTestId('away-status');
    expect(status.textContent).toContain('Away since 12 min ago');
    expect(status.textContent).toContain('Away from home (2 km from Home)');
    expect(status.textContent).toContain('Closed: discord, steam');
    expect(status.textContent).toContain('Model to restore: qwen36');
  });

  it('PATCHes enabled when the checkbox is toggled', async () => {
    vi.mocked(api.away.update).mockResolvedValue(away);
    renderSection();
    fireEvent.click(await screen.findByLabelText('Away profile'));
    await waitFor(() =>
      expect(api.away.update).toHaveBeenCalledWith({ enabled: true })
    );
  });

  it('PATCHes afterMinutes when the minutes change', async () => {
    vi.mocked(api.away.update).mockResolvedValue({
      ...home,
      settings: { ...home.settings, afterMinutes: 45 },
    });
    renderSection();
    const box = await screen.findByLabelText('Minutes away before switching');
    fireEvent.change(box, { target: { value: '45' } });
    fireEvent.blur(box);
    await waitFor(() =>
      expect(api.away.update).toHaveBeenCalledWith({ afterMinutes: 45 })
    );
  });

  it('shows a server rejection and reverts the control', async () => {
    vi.mocked(api.away.update).mockRejectedValue(
      new Error('afterMinutes must be between 1 and 1440')
    );
    renderSection();
    const box = (await screen.findByLabelText(
      'Minutes away before switching'
    )) as HTMLInputElement;
    fireEvent.change(box, { target: { value: '45' } });
    fireEvent.blur(box);
    expect((await screen.findByRole('alert')).textContent).toContain(
      'between 1 and 1440'
    );
    await waitFor(() => expect(box.value).toBe('30'));

    const check = screen.getByLabelText('Away profile') as HTMLInputElement;
    fireEvent.click(check);
    await waitFor(() => expect(api.away.update).toHaveBeenCalledTimes(2));
    expect(check.checked).toBe(false);
  });

  it('reverts an out-of-range minutes box without calling the server', async () => {
    renderSection();
    const box = (await screen.findByLabelText(
      'Minutes away before switching'
    )) as HTMLInputElement;
    fireEvent.change(box, { target: { value: '5000' } });
    fireEvent.blur(box);
    await waitFor(() => expect(box.value).toBe('30'));
    expect(api.away.update).not.toHaveBeenCalled();
  });

  it('shows lastError prominently', async () => {
    vi.mocked(api.away.get).mockResolvedValue({
      ...away,
      state: { ...away.state, lastError: 'model failed to load' },
    });
    renderSection();
    expect((await screen.findByRole('alert')).textContent).toContain(
      'model failed to load'
    );
  });

  it('disables everything when this is not the desktop', async () => {
    vi.mocked(api.away.get).mockResolvedValue({
      ...home,
      desktopFeatures: false,
    });
    renderSection();
    expect(
      await screen.findByText(
        'This server is not the desktop, so the away profile is unavailable.'
      )
    ).toBeTruthy();
    const controls = [
      ...document.querySelectorAll('input, select'),
    ] as HTMLInputElement[];
    expect(controls.length).toBe(5);
    expect(controls.every(c => c.disabled)).toBe(true);
  });

  it('polls every 15 s only while expanded', async () => {
    renderSection();
    await screen.findByTestId('away-status');
    expect(api.away.get).toHaveBeenCalledTimes(1);
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await vi.advanceTimersByTimeAsync(31_000);
    expect(api.away.get).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /Away profile/ }));
    await vi.advanceTimersByTimeAsync(16_000);
    expect(vi.mocked(api.away.get).mock.calls.length).toBeGreaterThan(1);
  });
});
