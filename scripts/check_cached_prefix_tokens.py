"""Count F1's cached prefix with count_tokens and fail below the floor (P6-S3-T02; 11 S5 "Caching").

    uv run --extra triage python scripts/check_cached_prefix_tokens.py              # exit 1 below the floor
    uv run --extra triage python scripts/check_cached_prefix_tokens.py --no-key-ok  # exit 0, with a warning, when no
                                                                                    # API credential is set
    uv run --extra triage python scripts/check_cached_prefix_tokens.py --compile    # and have the API compile F1's
                                                                                    # output format: one billed call

11 S5: "The build prints the cached-prefix token count from `count_tokens` and CI fails if it drops below 4,500, which
is the 4,096 minimum plus a deliberate margin." Trim the glosses below the model's minimum cacheable prefix and the API
caches nothing and reports nothing -- "no error, just a bill". This makes that a failed check instead.

What it counts. The prefix is tools/build/facetquery_prompt.py's two system blocks, built from the enums.json the
build writes, as `bench schema gen` renders them into site/worker/prompts/facet-query.system.ts (job 5's drift check
holds the committed file to that rendering). The model is config/ai-models.yaml's one active row whose used_by names
F1, because token counts are model-specific and caches are model-scoped. Three count_tokens calls, each with a
one-character user turn:

    probe     the user turn alone
    system    the system blocks and the user turn                 prefix = system - probe
    format    the same, plus F1's output_config.format            format = format - system

The gate is on `prefix`: the tokens of the blocks up to and including the cache breakpoint, which are what the cache
stores whatever else the request carries. The structured-outputs documentation says the format arrives with "an
additional system prompt explaining the expected output format" but not where it sits relative to the breakpoint, so
`format` is printed and not counted toward the floor. Measured on 2026-12-16, a first F1 call wrote 15,667 tokens
to the cache, the system blocks' 12,814 and the format prompt's 2,851 together, so today the format prompt sits inside
the cached prefix; the gate still credits only the system blocks, which lean on nothing the documentation leaves
unstated. The floor is facetquery_prompt.MIN_PREFIX_TOKENS (11 S5's
4,500); a floor below the model's own min_cacheable_tokens is refused as a configuration error, so moving F1 to a
model with a larger minimum fails here until the floor moves with it.

count_tokens is free and samples nothing, but it needs an API credential, which the SDK resolves from
ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN or a stored profile. With none, the check cannot run: it exits 2, or 0 with a
warning under --no-key-ok, which is how model-config.yml runs it until the maintainer adds the repository secret.

--compile. count_tokens counts the format without compiling it: it counted a FacetQuery schema that the API then
refused on every request, "Schema is too complex for compilation" (2026-12-16; tools/build/facetquery_schema.py
UNENUMERATED). With --compile the check also sends one real request: the format and the one-character user turn, no
system blocks, max_tokens 1. It is billed for some 3,000 input tokens and one output token, under a cent on F1's model,
and it exits 1 when the API refuses the format.

Exit status: 0 the prefix is at or above the floor, and under --compile the format compiles (or no credential under
--no-key-ok); 1 below the floor, the format refused, or the configuration is inconsistent; 2 the count could not be
made.
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

PROBE = [{'role': 'user', 'content': 'x'}]
NO_CREDENTIAL = 'Could not resolve authentication method'     # the SDK's TypeError when nothing resolves


class NoCredential(Exception):
    """The SDK found no API credential to send."""


class CountFailed(Exception):
    """The API did not answer a count."""


class FormatRefused(Exception):
    """The API refused F1's output format: it would refuse every F1 request."""


def counter(client):
    """count(**request) -> input_tokens, through the SDK's messages.count_tokens."""
    import anthropic

    def count(**request) -> int:
        try:
            return client.messages.count_tokens(**request).input_tokens
        except TypeError as e:
            if NO_CREDENTIAL in str(e):
                raise NoCredential(str(e)) from None
            raise
        except anthropic.AuthenticationError as e:
            raise CountFailed('the API refused the credential: %s' % e.message) from None
        except anthropic.APIStatusError as e:
            raise CountFailed('count_tokens answered %d: %s' % (e.status_code, e.message)) from None
        except anthropic.APIConnectionError as e:
            raise CountFailed('count_tokens could not be reached: %s' % e) from None
    return count


def compiler(client):
    """compile(**request) -> None, or FormatRefused: one max_tokens-1 request carrying only the output format."""
    import anthropic

    def compile_format(model: str, output_config: dict, **_) -> None:
        try:
            client.messages.create(model=model, max_tokens=1, messages=PROBE, output_config=output_config)
        except TypeError as e:
            if NO_CREDENTIAL in str(e):
                raise NoCredential(str(e)) from None
            raise
        except anthropic.BadRequestError as e:
            raise FormatRefused(e.message) from None
        except anthropic.AuthenticationError as e:
            raise CountFailed('the API refused the credential: %s' % e.message) from None
        except anthropic.APIStatusError as e:
            raise CountFailed('the compile request answered %d: %s' % (e.status_code, e.message)) from None
        except anthropic.APIConnectionError as e:
            raise CountFailed('the compile request could not be reached: %s' % e) from None
    return compile_format


def measure(count, request: dict) -> dict:
    """The three counts and the two differences, for one prefix request (facetquery_prompt.prefix_request)."""
    model, system, config = request['model'], request['system'], request['output_config']
    probe = count(model=model, messages=PROBE)
    with_system = count(model=model, system=system, messages=PROBE)
    with_format = count(model=model, system=system, output_config=config, messages=PROBE)
    return {'probe': probe, 'system': with_system, 'format': with_format,
            'prefix': with_system - probe, 'format_prompt': with_format - with_system}


def main(argv: list[str] | None = None, count=None, enums: dict | None = None, row: dict | None = None,
         compile_format=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--no-key-ok', action='store_true',
                    help='exit 0 with a warning when no API credential is set, instead of 2')
    ap.add_argument('--compile', action='store_true',
                    help="also send one billed max_tokens-1 request, so the API compiles F1's output format")
    args = ap.parse_args(argv)

    from tools.build import emit, facetquery_prompt as fp, facetquery_schema as fq
    try:
        row = fp.model_row() if row is None else row
        enums = emit.nfc(emit.enums_artifact()) if enums is None else enums
        request = fp.prefix_request(enums, row)
    except fq.Refused as e:
        print('check_cached_prefix_tokens: FAIL  %s' % e)
        return 1
    floor, minimum = fp.MIN_PREFIX_TOKENS, row['min_cacheable_tokens']
    if floor < minimum:
        print('check_cached_prefix_tokens: FAIL  the floor %d is below %s\'s minimum cacheable prefix %d; raise '
              'MIN_PREFIX_TOKENS in tools/build/facetquery_prompt.py' % (floor, row['id'], minimum))
        return 1

    if count is None:
        try:
            import anthropic
        except ImportError:
            print('check_cached_prefix_tokens: the SDK is not installed: uv sync --extra triage')
            return 2
        client = anthropic.Anthropic()
        count = counter(client)
        if compile_format is None:
            compile_format = compiler(client)
    try:
        m = measure(count, request)
        refused = None
        if args.compile:
            try:
                compile_format(**request)
            except FormatRefused as e:
                refused = str(e)
    except NoCredential:
        message = ('no API credential is set (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN or a stored profile), so the '
                   'prefix was not counted')
        if args.no_key_ok:
            if os.environ.get('GITHUB_ACTIONS'):          # a workflow command is read only at the start of a line
                print('::warning title=cached prefix not counted::check_cached_prefix_tokens: %s' % message)
            else:
                print('check_cached_prefix_tokens: WARN  %s' % message)
            return 0
        print('check_cached_prefix_tokens: %s' % message)
        return 2
    except CountFailed as e:
        print('check_cached_prefix_tokens: %s' % e)
        return 2

    print('model %s, minimum cacheable prefix %d, floor %d' % (row['id'], minimum, floor))
    print('system blocks (the cached prefix)  %6d tokens  (%d with the probe turn, %d without)'
          % (m['prefix'], m['system'], m['probe']))
    print('format prompt (not counted)        %6d tokens' % m['format_prompt'])
    print('whole stable prefix                %6d tokens' % (m['prefix'] + m['format_prompt']))
    failed = False
    if m['prefix'] < floor:
        print('check_cached_prefix_tokens: FAIL  %d < %d: below the floor the cache stops being written, with no '
              'error' % (m['prefix'], floor))
        failed = True
    else:
        print('check_cached_prefix_tokens: OK    %d >= %d' % (m['prefix'], floor))
    if refused is not None:
        print('check_cached_prefix_tokens: FAIL  the API refuses the output format, so it would refuse every F1 '
              'request: %s' % refused)
        failed = True
    elif args.compile:
        print('check_cached_prefix_tokens: OK    the API compiles the output format')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
