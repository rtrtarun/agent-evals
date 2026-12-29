import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import globals from "globals";
import tseslint from "typescript-eslint";

// Recorded responses are untrusted (PL23.R2): nothing may inject HTML.
const noHtmlInjection = [
  "error",
  {
    selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
    message: "Recorded text is untrusted: render it as text, never as HTML.",
  },
  {
    selector: "AssignmentExpression[left.property.name=/^(innerHTML|outerHTML)$/]",
    message: "Recorded text is untrusted: never assign innerHTML or outerHTML.",
  },
  {
    selector: "CallExpression[callee.property.name='insertAdjacentHTML']",
    message: "Recorded text is untrusted: never insert HTML.",
  },
];

export default tseslint.config(
  { ignores: ["dist", "node_modules", "src/api/schema.ts", "playwright-report", "test-results", "demo/out"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    languageOptions: { globals: { ...globals.browser } },
    plugins: { "react-hooks": reactHooks },
    rules: {
      ...reactHooks.configs.recommended.rules,
      "no-restricted-syntax": noHtmlInjection,
      "no-eval": "error",
      "no-implied-eval": "error",
    },
  },
);
