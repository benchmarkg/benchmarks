"""F1's cached system prefix and its token gate (P6-S3-T02; tools/build/facetquery_prompt.py,
scripts/check_cached_prefix_tokens.py, site/worker/prompts/; 11 S5 "Caching").

The verify: `python scripts/check_cached_prefix_tokens.py`. Done when: "Trimming the glosses below the cacheable
minimum fails the build instead of silently doubling the bill."

The real count needs an API credential, so the gate runs here against a counter that charges one token per five
characters of the request. On claude-haiku-4-5 count_tokens put the system blocks at 12,814 tokens, at 6,085 with every
gloss emptied and at 4,490 with every gloss and label emptied (2026-12-16); the counter puts each of the three on the
same side of the 4,500 floor. That is enough to show the arithmetic and the exits: the full prefix passes, the glosses
alone no longer hold it up, the same prefix with its glosses and labels trimmed fails, and a run with no credential, a
refused credential or a floor below the model's minimum each ends the way the script's docstring says. Then the prefix itself, one block per step of the task: the
stable prefix and its one breakpoint, the glossary drawn from enums.json, the model and the floor from
config/ai-models.yaml, and the worker modules, read through Node as the worker will read them.
"""
import copy
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from tools.build import codegen, emit  # noqa: E402
from tools.build import facetquery_prompt as fp  # noqa: E402
from tools.build import facetquery_schema as fq  # noqa: E402

NODE = shutil.which('node')
needs_node = pytest.mark.skipif(NODE is None, reason='node is not installed')
TS = os.path.join(ROOT, *fp.TS_PATH.split('/'))
CACHE_CHECK = os.path.join(ROOT, 'site', 'worker', 'prompts', 'cache-check.ts')
# The TypeError anthropic 1.11.0 raises before sending anything when no credential resolves, quotes included.
SDK_NO_CREDENTIAL = ('"Could not resolve authentication method. Expected one of api_key, auth_token, or '
                     'credentials to be set. Or for one of the `X-Api-Key` or `Authorization` headers to be '
                     'explicitly omitted"')
FQR = re.compile(r'\b[a-z_]+:[a-z0-9][a-z0-9/-]*[a-z0-9]')


def load_script():
    spec = importlib.util.spec_from_file_location('check_cached_prefix_tokens',
                                                  os.path.join(ROOT, 'scripts', 'check_cached_prefix_tokens.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load_script()


@pytest.fixture(scope='module')
def enums() -> dict:
    return emit.nfc(emit.enums_artifact())


@pytest.fixture(scope='module')
def row() -> dict:
    return fp.model_row()


def fifth(**request) -> int:
    """A stand-in for count_tokens: one token per five characters of what the request sends (module docstring)."""
    body = json.dumps({k: request.get(k) for k in ('system', 'output_config', 'messages')}, ensure_ascii=False)
    return len(body) // 5


def trimmed(enums: dict, labels: bool = True) -> dict:
    """enums.json with every gloss emptied, and with `labels` every label too: the edit the gate exists to catch.
    Measured on claude-haiku-4-5, the first leaves the prefix at 6,085 tokens, the second at 4,490 (module docstring)."""
    out = copy.deepcopy(enums)
    for vocabulary in out['vocabularies'].values():
        for term in vocabulary['terms']:
            for key in ('gloss', 'label') if labels else ('gloss',):
                if term.get(key):
                    term[key] = ''
    return out


# ---- the gate ---------------------------------------------------------------------------------------------------

def test_the_full_prefix_clears_the_floor(enums, row, capsys):
    assert script.main([], count=fifth, enums=enums, row=row) == 0
    out = capsys.readouterr().out
    assert 'OK' in out and 'claude-haiku-4-5' in out and 'floor 4500' in out


def test_trimming_the_glosses_below_the_minimum_fails_the_build(enums, row, capsys):
    assert script.main([], count=fifth, enums=trimmed(enums), row=row) == 1
    assert 'FAIL' in capsys.readouterr().out


def test_the_glosses_alone_no_longer_hold_the_prefix_up(enums, row):
    """With the subdomains glossed (facetquery_schema.UNENUMERATED), emptying every gloss leaves the prefix above
    the floor; it takes the labels too."""
    assert script.main([], count=fifth, enums=trimmed(enums, labels=False), row=row) == 0


def test_the_gate_counts_the_system_blocks_and_not_the_format_prompt(enums, row):
    request = fp.prefix_request(enums, row)
    m = script.measure(fifth, request)
    assert m['prefix'] == m['system'] - m['probe'] > 0
    assert m['format_prompt'] == m['format'] - m['system'] > 0
    # A prefix that clears the floor only with the format prompt counted still fails.
    floor = fp.MIN_PREFIX_TOKENS

    def short(**r):
        base = 10 + (floor - 100 if r.get('system') else 0)
        return base + (2000 if r.get('output_config') else 0)
    assert script.main([], count=short, enums=enums, row=row) == 1


def test_every_request_counts_against_the_f1_model(enums, row):
    seen = []

    def spy(**r):
        seen.append(r['model'])
        return fifth(**r)
    script.measure(spy, fp.prefix_request(enums, row))
    assert seen == [row['id']] * 3


def test_a_floor_below_the_models_minimum_is_a_configuration_error(enums, row, capsys):
    bigger = dict(row, min_cacheable_tokens=fp.MIN_PREFIX_TOKENS + 1)
    assert script.main([], count=fifth, enums=enums, row=bigger) == 1
    assert 'below' in capsys.readouterr().out


def test_no_credential_exits_2_or_warns_under_no_key_ok(enums, row, capsys, monkeypatch):
    def none(**r):
        raise script.NoCredential(script.NO_CREDENTIAL)
    assert script.main([], count=none, enums=enums, row=row) == 2
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    assert script.main(['--no-key-ok'], count=none, enums=enums, row=row) == 0
    assert 'WARN' in capsys.readouterr().out
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    assert script.main(['--no-key-ok'], count=none, enums=enums, row=row) == 0
    assert capsys.readouterr().out.startswith('::warning title=cached prefix not counted::')


def test_a_failed_count_exits_2_even_under_no_key_ok(enums, row):
    def refused(**r):
        raise script.CountFailed('the API refused the credential')
    assert script.main(['--no-key-ok'], count=refused, enums=enums, row=row) == 2


def test_compile_fails_the_check_on_a_refused_format_and_runs_only_when_asked(enums, row, capsys):
    calls = []

    def refuses(**request):
        calls.append(request['model'])
        raise script.FormatRefused('Schema is too complex for compilation.')
    assert script.main([], count=fifth, enums=enums, row=row, compile_format=refuses) == 0 and calls == []
    assert script.main(['--compile'], count=fifth, enums=enums, row=row, compile_format=refuses) == 1
    out = capsys.readouterr().out
    assert calls == ['claude-haiku-4-5'] and 'refuses the output format' in out and 'too complex' in out
    assert script.main(['--compile'], count=fifth, enums=enums, row=row, compile_format=lambda **r: None) == 0
    assert 'the API compiles the output format' in capsys.readouterr().out


def test_the_sdk_compiler_sends_only_the_format_and_maps_a_400_to_a_refusal():
    anthropic = pytest.importorskip('anthropic')
    httpx2 = pytest.importorskip('httpx2')                   # the SDK's HTTP client (anthropic 1.11.0)
    sent = []

    class Messages:
        def __init__(self, error):
            self.error = error

        def create(self, **request):
            sent.append(request)
            if self.error:
                raise self.error

    class Client:
        def __init__(self, error=None):
            self.messages = Messages(error)

    script.compiler(Client())(model='m', output_config={'format': {}}, system=['ignored'])
    assert sent == [{'model': 'm', 'max_tokens': 1, 'messages': script.PROBE, 'output_config': {'format': {}}}]
    response = httpx2.Response(400, request=httpx2.Request('POST', 'https://api.invalid/v1/messages'))
    error = anthropic.BadRequestError('Schema is too complex for compilation.', response=response, body=None)
    with pytest.raises(script.FormatRefused):
        script.compiler(Client(error))(model='m', output_config={})


def test_the_sdk_counter_tells_a_missing_credential_from_other_errors():
    pytest.importorskip('anthropic')

    class Messages:
        def __init__(self, error):
            self.error = error

        def count_tokens(self, **request):
            raise self.error

    class Client:
        def __init__(self, error):
            self.messages = Messages(error)

    with pytest.raises(script.NoCredential):
        script.counter(Client(TypeError(SDK_NO_CREDENTIAL)))(model='m', messages=[])
    with pytest.raises(TypeError):
        script.counter(Client(TypeError('something else')))(model='m', messages=[])


# ---- the stable prefix ------------------------------------------------------------------------------------------

def test_two_system_blocks_with_the_one_breakpoint_on_the_last(enums):
    blocks = fp.system_blocks(enums)
    assert [b['type'] for b in blocks] == ['text', 'text']
    assert [('cache_control' in b) for b in blocks] == [False, True]
    assert blocks[-1]['cache_control'] == {'type': 'ephemeral'}       # the five-minute TTL (11 S5)
    assert blocks[1]['text'].startswith('GLOSSARY')


def test_the_prefix_is_byte_identical_across_builds(enums):
    assert json.dumps(fp.system_blocks(enums)) == json.dumps(fp.system_blocks(emit.nfc(emit.enums_artifact())))


def test_nothing_volatile_sits_in_the_prefix(enums):
    text = '\n'.join(b['text'] for b in fp.system_blocks(enums))
    assert not re.search(r'\b(19|20)\d\d-\d\d-\d\d\b', text)            # no date
    assert not re.search(r'\b[0-9a-f]{12,}\b', text)                    # no hash or id
    assert '{' not in text and '}' not in text                          # no unfilled placeholder


def test_the_glossary_holds_every_value_once(enums):
    glossary = fp.glossary(enums)
    lines = glossary.split('\n')
    for slot, (vocabulary, _) in fq.FIELDS.items():
        if vocabulary is None:
            continue
        for value in fq.slot_values(enums, slot):
            starts = [line for line in lines if line == value or line.startswith(value + ' -- ')]
            assert len(starts) == 1, (slot, value)


def test_every_gloss_is_the_enums_json_string(enums):
    glossary = fp.glossary(enums)
    for slot, (vocabulary, _) in fq.FIELDS.items():
        if vocabulary is None:
            continue
        for term in fq.slot_terms(enums, slot):
            if term.get('gloss'):
                assert term['gloss'].strip() in glossary, (slot, term['id'])


def test_the_subdomains_reach_the_model_through_the_glossary_alone(enums):
    """The format schema cannot enumerate them (facetquery_schema.UNENUMERATED), so the glossary is the list."""
    schema = fp.output_config(enums)['format']
    assert schema['type'] == 'json_schema'
    assert schema['schema']['$defs']['Facets']['properties']['domain_subdomain']['items'] == {'type': 'string'}
    lines = set(fp.glossary(enums).split('\n'))
    subdomains = fq.slot_values(enums, 'domain_subdomain')
    assert len(subdomains) > 100
    assert all(any(line == v or line.startswith(v + ' -- ') for line in lines) for v in subdomains)


def test_every_value_the_instructions_name_exists(enums):
    known = {v for slot in fq.FIELDS if fq.FIELDS[slot][0] for v in fq.slot_values(enums, slot)}
    named = set(FQR.findall(fp.system_blocks(enums)[0]['text']))
    assert named and named <= known, sorted(named - known)


def test_the_instructions_name_every_declared_homograph(enums):
    pairs = fp.homograph_pairs()
    assert len(pairs) == 4
    text = fp.system_blocks(enums)[0]['text']
    for capability, subdomain in pairs:
        assert '%s and %s' % (capability, subdomain) in text


def test_no_homograph_pair_is_refused():
    with pytest.raises(fq.Refused):
        fp.instructions([])


def test_the_version_moves_with_a_gloss_and_with_the_schema(enums):
    blocks, config = fp.system_blocks(enums), fp.output_config(enums)
    v = fp.version(blocks, config)
    assert re.fullmatch(r'facet-query-v1\+[0-9a-f]{12}', v)
    assert fp.version(fp.system_blocks(trimmed(enums)), config) != v
    other = copy.deepcopy(config)
    other['format']['schema']['description'] += ' '
    assert fp.version(blocks, other) != v


# ---- the model and the floor ------------------------------------------------------------------------------------

def test_the_f1_row_is_the_one_the_plan_names(row):
    assert row['id'] == 'claude-haiku-4-5' and row['status'] == 'active'
    assert row['min_cacheable_tokens'] == 4096 <= fp.MIN_PREFIX_TOKENS == 4500


def test_the_f1_row_is_refused_unless_exactly_one_active_row_names_it(tmp_path):
    from schema.taxonomy import read_yaml
    doc = read_yaml(fp.CONFIG)

    def write(models):
        path = tmp_path / 'ai-models.yaml'
        path.write_text(json.dumps(dict(doc, models=models), default=str), encoding='utf-8')   # JSON is YAML
        return str(path)
    f1 = [m for m in doc['models'] if 'F1' in (m.get('used_by') or [])]
    rest = [m for m in doc['models'] if m not in f1]
    with pytest.raises(fq.Refused):
        fp.model_row(write(rest))
    with pytest.raises(fq.Refused):
        fp.model_row(write(rest + f1 + [dict(f1[0], id='twin')]))
    with pytest.raises(fq.Refused):
        fp.model_row(write(rest + [dict(f1[0], status='deprecated')]))


# ---- the worker modules -----------------------------------------------------------------------------------------

def test_the_committed_module_is_the_rendering():
    path, content = codegen.facetquery_prompt()
    assert path == fp.TS_PATH
    with open(TS, encoding='utf-8', newline='') as fh:
        assert fh.read() == content


def node_import(module: str, expression: str):
    url = json.dumps('file:///' + module.replace('\\', '/'))
    driver = 'const m = await import(%s);\nconsole.log(JSON.stringify(%s));' % (url, expression)
    r = subprocess.run([NODE, '--input-type=module', '-e', driver], capture_output=True, text=True, encoding='utf-8',
                       cwd=ROOT)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@needs_node
def test_the_worker_reads_the_same_prefix(enums, row):
    got = node_import(TS, '{system: m.SYSTEM, model: m.MODEL, min: m.MIN_PREFIX_TOKENS, '
                          'modelMin: m.MODEL_MIN_CACHEABLE_TOKENS, version: m.PROMPT_VERSION, '
                          'schema: m.OUTPUT_FORMAT_SCHEMA_PATH}')
    assert got['system'] == fp.system_blocks(enums)
    assert got['model'] == row['id'] and got['modelMin'] == row['min_cacheable_tokens']
    assert got['min'] == fp.MIN_PREFIX_TOKENS
    assert got['version'] == fp.version(fp.system_blocks(enums), fp.output_config(enums))
    assert got['schema'] == fq.SCHEMA


@needs_node
def test_the_runtime_check_reads_the_usage_rather_than_assuming():
    cases = {
        'read': {'input_tokens': 40, 'cache_read_input_tokens': 6000, 'cache_creation_input_tokens': 0},
        'write': {'input_tokens': 40, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 6000},
        'none': {'input_tokens': 10040, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0},
        'absent': {'input_tokens': 10040},
        'short': {'input_tokens': 9000, 'cache_read_input_tokens': 1000, 'cache_creation_input_tokens': 0},
    }
    got = node_import(CACHE_CHECK, 'Object.fromEntries(Object.entries(%s).map(([k, u]) => [k, m.cacheReport(u, 4500)]))'
                      % json.dumps(cases))
    assert got['read'] == {'verdict': 'read', 'cachedTokens': 6000, 'problem': None}
    assert got['write'] == {'verdict': 'write', 'cachedTokens': 6000, 'problem': None}
    for name in ('none', 'absent', 'short'):
        assert got[name]['verdict'] == 'uncached' and got[name]['problem'], name
    assert 'neither read from nor written' in got['none']['problem']
    assert 'fewer than 4500' in got['short']['problem']
