import type { LivePage } from '../pages/live';
/** Keep the existing application's route table literal for its rewrite guard. */
export function liveRoute(root: HTMLElement, page: LivePage): (params?: Record<string, string>) => Promise<void> {
  return async (params) => {
    const path = window.location.pathname;
    try {
      const live = await import('../pages/live');
      if (window.location.pathname !== path) return;
      await live.renderLive(root, page, params?.id);
    } catch {
      if (window.location.pathname === path) root.textContent = 'Could not read the live view. Reload to try again.';
    }
  };
}
