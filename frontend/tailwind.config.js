/**
 * Midnight Transit design tokens — 午夜行车图.
 *
 * The world lends type, palette, density and one signature move (the live
 * transit diagram). Layout, navigation and controls stay standard web.
 *
 * Surfaces & text (dark enamel first):
 *   paper      midnight ground        #0F1C33
 *   surface    panel enamel           #16243F
 *   ink        porcelain text         #F4F6FA
 *   ink-soft   soft porcelain         #C3CEDF
 *   muted      tertiary (AA on both)  #93A3BE
 *
 * Accents / line inks:
 *   brand          cobalt (links/active/primary fill)  #5B93FF
 *   accent         scarlet (alert line)                #E4573D
 *   accent-text    AA scarlet for text                 #FF8A75
 *   lime           green (supervisor line)             #3FA66A
 *   warning        amber (degraded)                    #E8A33D
 *   warning-text   AA amber for text                   #F2BE6B
 *   danger         AA red for text                     #FF6B5A
 *
 * Agent line inks live in src/lib/agents.ts (AGENT_* COLORS).
 * @type {import('tailwindcss').Config}
 */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        paper: '#0f1c33',
        surface: '#16243f',
        ink: '#f4f6fa',
        'ink-soft': '#c3cedf',
        muted: '#93a3be',
        brand: '#5b93ff',
        accent: '#e4573d',
        'accent-text': '#ff8a75',
        lime: '#3fa66a',
        warning: '#e8a33d',
        'warning-text': '#f2be6b',
        danger: '#ff6b5a',
      },
      fontFamily: {
        sans: ['Overpass', 'ui-sans-serif', 'system-ui', 'sans-serif'],
        display: ['Overpass', 'ui-sans-serif', 'sans-serif'],
        tech: ['Overpass', 'ui-sans-serif', 'sans-serif'],
        mono: ['"Overpass Mono"', 'ui-monospace', 'monospace'],
      },
      borderColor: {
        hud: 'rgba(244,246,250,0.12)',
        hud2: 'rgba(91,147,255,0.5)',
        dim: 'rgba(244,246,250,0.07)',
      },
      letterSpacing: {
        micro: '0.14em',
        tight2: '-0.03em',
      },
      boxShadow: {
        panel: '0 1px 0 rgba(244,246,250,0.04), 0 10px 30px rgba(0,0,0,0.30)',
        lift: '0 16px 40px rgba(0,0,0,0.38)',
      },
      animation: {
        reveal: 'reveal .6s cubic-bezier(.16,1,.3,1) both',
        bloom: 'bloom .5s cubic-bezier(.16,1,.3,1) both',
      },
      keyframes: {
        reveal: {
          from: { opacity: '0', transform: 'translateY(16px)' },
          to: { opacity: '1', transform: 'none' },
        },
        bloom: {
          from: { opacity: '0', transform: 'scale(.6)' },
          to: { opacity: '1', transform: 'scale(1)' },
        },
      },
    },
  },
  plugins: [],
}
