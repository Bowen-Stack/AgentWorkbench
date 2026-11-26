/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        /* PRISM palette */
        paper: '#f3f4f2',
        card: '#fbfbf9',
        ink: '#0d1117',
        ink2: '#5b6270',
        /* FE-01: #8a9099 was 2.9:1 on paper; #656c7a reaches WCAG AA (>=4.5:1). */
        mut: '#656c7a',
        electric: '#4f46e5',
        accent: '#0ea5e9',
        lime: '#c6f24e',
        danger: '#be123c',

        /* semantic aliases kept for existing components */
        space: '#f3f4f2',
        hull: '#fbfbf9',
        panel: '#fbfbf9',
        teal: '#4f46e5',
        cyan: '#0ea5e9',
        amber: '#f59e0b',
        rose: '#e11d48',
        /* FE-01: AA-compliant dark text variants of the bright accents above. */
        amberink: '#b45309',
        cyanink: '#0e7490',
        roseink: '#be123c',
        violet: '#7c3aed',
        frost: '#0d1117',
        slate: '#656c7a',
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
