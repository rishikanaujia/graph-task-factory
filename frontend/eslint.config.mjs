import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const config = [
  ...nextVitals,
  ...nextTs,
  // Generated from the API's description; never edited by hand.
  { ignores: [".next/**", "node_modules/**", "next-env.d.ts", "src/api/schema.d.ts"] },
];

export default config;
