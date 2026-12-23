// Copies the canonical Genie system prompt (shared with evals/run.py) into a TypeScript module.
// Run automatically by `npm run dev` and `npm run build`, or manually with `npm run sync-prompt`.
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const source = join(here, '..', '..', 'evals', 'prompts', 'genie_system_prompt.txt');
const target = join(here, '..', 'lib', 'system-prompt.ts');

const prompt = readFileSync(source, 'utf8').trim();
mkdirSync(dirname(target), { recursive: true });
const file = `// AUTO-GENERATED from evals/prompts/genie_system_prompt.txt by scripts/sync-prompt.mjs. Do not edit by hand.\nexport const SYSTEM_PROMPT = ${JSON.stringify(prompt)};\n`;
writeFileSync(target, file, 'utf8');
console.log(`[sync-prompt] wrote ${target} (${prompt.length} chars)`);
