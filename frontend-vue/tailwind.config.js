/** @type {import('tailwindcss').Config} */
export default {
  darkMode: ['class', '.dark'],
  content: ['./index.html', './src/**/*.{vue,ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: 'var(--bg)',
        panel: 'var(--panel)',
        line: 'var(--line)',
        ink: 'var(--ink)',
        mut: 'var(--mut)',
        acc: 'var(--acc)',
        wash: 'var(--wash)',
      },
      borderRadius: {
        composer: '22px',
        card: '14px',
        control: '10px',
      },
      boxShadow: {
        composer: '0 10px 85px #8750ff16',
      },
      fontFamily: {
        sans: ['system-ui', '-apple-system', '"Microsoft YaHei"', '"PingFang SC"', '"Noto Sans CJK SC"', 'sans-serif'],
      },
    },
  },
  plugins: [],
}
