/**
 * PRISM design tokens (FE-07: semantic naming).
 *
 * Surfaces & text:
 *   paper      page background          #f3f4f2
 *   surface    card / panel background  #fbfbf9
 *   ink        primary text             #0d1117
 *   ink-soft   secondary text           #5b6270
 *   muted      tertiary text (AA >=4.5:1 on paper, FE-01)  #656c7a
 *
 * Accents:
 *   brand          primary indigo accent            #4f46e5
 *   accent         cyan accent (decorative)         #0ea5e9
 *   accent-text    AA-safe cyan for text             #0e7490
 *   lime           highlight on dark surfaces        #c6f24e
 *   warning        amber (decorative borders/LEDs)   #f59e0b
 *   warning-text   AA-safe amber for text            #b45309
 *   danger         AA-safe rose for text             #be123c
 *
 * The old misleading aliases (teal=indigo, frost=ink, slate, space/hull/panel,
 * amberink/cyanink/roseink, …) were removed; components use the semantic names.
 * Agent-specific accents live in src/lib/agents.ts (AGENT_* COLORS).
 * @type {import('tailwindcss').Config}
 */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        paper: '#f3f4f2',
        surface: '#fbfbf9',
        ink: '#0d1117',
        'ink-soft': '#5b6270',
        muted: '#656c7a',
        brand: '#4f46e5',
        accent: '#0ea5e9',
        'accent-text': '#0e7490',
        lime: '#c6f24e',
        warning: '#f59e0b',
        'warning-text': '#b45309',
        danger: '#be123c',
      },
      fontFamily: {
        sans: ['Inter', 'ui-sans-serif', 'system-ui', 'sans-serif'],
        display: ['"Space Grotesk"', 'Inter', 'sans-serif'],
        tech: ['"Space Grotesk"', 'Inter', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'monospace'],
        pixel: ['"JetBrains Mono"', 'ui-monospace', 'monospace'],
      },
      borderColor: {
        hud: 'rgba(13,17,23,0.10)',
        hud2: 'rgba(79,70,229,0.38)',
        dim: 'rgba(13,17,23,0.07)',
      },
      letterSpacing: {
        micro: '0.16em',
        tight2: '-0.055em',
      },
      boxShadow: {
        glass: '0 30px 80px rgba(13,17,23,0.12), inset 0 1px 0 rgba(255,255,255,0.9)',
        lift: '0 24px 54px rgba(79,70,229,0.18)',
      },
      animation: {
        'spin-slow': 'spin 5s linear infinite',
        'spin-slower': 'spin 40s linear infinite',
        blip: 'blip 1.8s ease-in-out infinite',
        sheen: 'sheen 6s ease-in-out infinite',
        'float-tag': 'floatTag 5s ease-in-out infinite',
        'bar-pulse': 'barPulse 2.6s ease-in-out infinite alternate',
      },
      keyframes: {
        blip: { '50%': { boxShadow: '0 0 0 8px rgba(79,70,229,0)' } },
        sheen: {
          '0%,60%': { transform: 'translateX(-100%)' },
          '100%': { transform: 'translateX(100%)' },
        },
        floatTag: { '50%': { transform: 'translateY(-12px)' } },
        barPulse: {
          to: { filter: 'brightness(1.35)', transform: 'scaleY(.82)', transformOrigin: 'bottom' },
        },
      },
    },
  },
  plugins: [],
}
