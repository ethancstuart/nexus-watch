// Synthetic test-only records; never loaded by production routes.
export function item(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 'event-1',
    title: 'Issuer bulletin',
    kind: 'FACT',
    sample: false,
    checked: true,
    domain: 'hazards',
    evidence_ids: ['evidence-1'],
    time: { iso: '2026-11-30T12:00:00Z', text: 'Issuer timestamp verbatim' },
    lenses: ['all'],
    status: 'NEW',
    so_what: 'Read the issuer bulletin.',
    ...overrides,
  };
}
export function fixture() {
  return {
    meta: {
      contract: 'edition/1',
      edition_id: 'edition-1',
      as_of: '2026-11-30T13:30:00Z',
      window: { from: '2026-11-29T13:30:00Z', to: '2026-11-30T13:30:00Z' },
      adapters: [],
    },
    files: {
      domains: { domains: [{ id: 'hazards', name: 'Hazards' }], lenses: [] },
      brief: { lines: [item()], status_lines: [] },
      events: { events: [item()] },
      evidence: {
        evidence: [
          {
            evidence_id: 'evidence-1',
            sample: false,
            issuer: 'Test issuer',
            read_health: 'ok',
            quote: '<script>verbatim text</script>',
          },
        ],
      },
      links: { links: [] },
      coverage: { sources: [] },
      forecasts: { forecasts: [], record: [] },
      guidance: { items: [] },
      'readiness-rules': { rules: [] },
    },
  };
}
