/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ['"Heebo"', '"Segoe UI"', "system-ui", "-apple-system", "Arial", "sans-serif"],
        mono: [
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "Monaco",
          "Consolas",
          '"Liberation Mono"',
          "monospace",
        ],
      },
      colors: {
        canvas: "var(--bg)",
        sidebar: "var(--paper)",
        surface: "var(--paper)",
        elevated: "var(--wash)",
        subtle: "var(--wash)",
        tint: "var(--tint)",
        accent: "var(--accent)",
        ink: {
          primary: "var(--ink)",
          secondary: "var(--muted)",
          muted: "var(--soft)",
          faint: "var(--soft)",
        },
      },
      borderColor: {
        subtle: "var(--rule)",
        DEFAULT: "var(--line)",
        strong: "var(--control)",
      },
      boxShadow: {
        panel: "var(--shade)",
        popover: "var(--shadow-popover)",
        dialog: "var(--shadow-dialog)",
      },
      transitionTimingFunction: {
        expo: "var(--ease-out-expo)",
      },
    },
  },
  plugins: [],
};
