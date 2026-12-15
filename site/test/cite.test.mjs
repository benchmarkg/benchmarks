// site/test/cite.test.mjs -- src/lib/cite.ts's BibTeX escaping. A title holding every BibTeX special
// (test/fixtures/bibtex-specials.json) is written as the fixture's line: each special escaped once, so the
// braces of the \textbackslash{} a backslash becomes are not escaped again. tests/build/test_citation_formats.py
// holds tools/build/citation.py, which reads the built cite.bib back, to the same fixture.
//
//   cd site && node --test test/cite.test.mjs
//
// The module imports ./repo without an extension, as the site's modules do, so it is loaded through Vite, the way
// croissant.test.mjs loads its module.
import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { getViteConfig } from 'astro/config';
import { createServer } from 'vite';

const SITE = fileURLToPath(new URL('../', import.meta.url));
const SPECIALS = JSON.parse(readFileSync(new URL('./fixtures/bibtex-specials.json', import.meta.url), 'utf-8'));
const FACTS = {
  entity_id: 'alpha-bench', title: SPECIALS.title, commit_sha: 'a'.repeat(40), release_doi: null, release_tag: null,
  retrieved_at: '2026-12-15', yaml_path: 'data/benchmarks/code/alpha-bench.yaml', index_title: 'An index',
};

let server;
let cite;
before(async () => {
  const config = await getViteConfig({ logLevel: 'silent' }, { logLevel: 'silent' })({ command: 'serve', mode: 'test' });
  server = await createServer({ ...config, root: SITE, configFile: false, logLevel: 'silent', appType: 'custom',
    server: { middlewareMode: true, hmr: false, ws: false } });
  cite = await server.ssrLoadModule('/src/lib/cite.ts');
});
after(async () => { await server?.close(); });

test('every BibTeX special in a title is escaped once', () => {
  const line = cite.bibtex(FACTS).split('\n').find((l) => l.startsWith('  title = '));
  assert.equal(line, `  title = {${SPECIALS.bibtex}},`);
});

test('the other formats carry the title as given', () => {
  assert.equal(JSON.parse(cite.cslJson(FACTS))[0].title, SPECIALS.title);
});
