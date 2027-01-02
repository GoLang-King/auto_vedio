/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        studio: {
          bg: "#0b0d11",
          panel: "#13161d",
          elevated: "#1a1f29",
          hover: "#283346",
          outline: "#49576e",
          border: "#262d3b",
          accent: "#3b82f6",
          amber: "#f59e0b",
          emerald: "#10b981",
          danger: "#ef4444",
          text: "#e6ebf5",
          muted: "#8c97ab",
        },
      },
      fontFamily: {
        sans: ["system-ui", "Segoe UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "sans-serif"],
        mono: ["ui-monospace", "Consolas", "monospace"],
      },
    },
  },
  plugins: [],
};
