import globals from "globals";
const rules = {
  "no-undef": "error",
  "no-unreachable": "error",
  "no-dupe-keys": "error",
  "no-redeclare": "error",
  "no-unused-vars": ["error", { args: "none", caughtErrors: "none" }],
  "no-constant-condition": "error",
};
export default [
  {
    files: ["src/meeting_agent/web/studio/*.js"],
    languageOptions: { globals: globals.browser },
    rules,
  },
  {
    files: [
      "scripts/studio_browser.mjs",
      "scripts/studio_disclosure.mjs",
      "scripts/check_field_view.mjs",
      "scripts/check_tour.mjs",
    ],
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
    rules,
  },
];
