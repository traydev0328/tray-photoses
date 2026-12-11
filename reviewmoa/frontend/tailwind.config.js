/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: { ink: "#111827", brand: { DEFAULT: "#2563eb", soft: "#eff6ff" } },
      keyframes: { up: { from: { opacity: "0", transform: "translateY(6px)" }, to: { opacity: "1", transform: "none" } } },
      animation: { up: "up .25s ease-out both" },
    },
  },
  plugins: [],
};
