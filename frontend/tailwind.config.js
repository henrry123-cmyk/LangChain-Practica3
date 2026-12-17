/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      fontFamily: {
        sans: ['Inter', 'ui-sans-serif', 'system-ui', 'sans-serif'],
      },
      colors: {
        ink: '#101511',
        forest: '#173b2c',
        mint: '#d9f4e3',
        lime: '#c4f268',
      },
      boxShadow: {
        panel: '0 24px 80px rgba(13, 30, 21, 0.12)',
      },
    },
  },
  plugins: [],
}
