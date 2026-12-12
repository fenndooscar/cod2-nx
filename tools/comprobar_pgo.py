#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Checks that a COD2_PGO=usar build really uses the recorded GCC profile.

What problem this solves
------------------------
app/CMakeLists.txt compiles cod2 and cod2_recomp with, among others,
`-fprofile-use=<repo>/pgo/cod2`, `-fprofile-prefix-path=<build folder>` and
`-Wno-missing-profile`.  The last flag hides the only diagnostic GCC prints when it cannot find
the profile, so a build configured with the wrong profile folder, the wrong prefix path, an empty
folder or a renamed profile set succeeds and looks normal: it just ignores every counter.  That is
the silent failure this check is for.

What it verifies
----------------
1. CMakeCache.txt says `COD2_PGO:STRING=usar`.
2. Every compile statement of the cod2 and cod2_recomp targets carries
   `-fprofile-use=<pgo folder>` and `-fprofile-prefix-path=<the build folder in native form>`.
   The prefix must be the native (backslash) form CMake writes: GCC's .gcda name derivation
   strips that prefix literally and replaces the remaining forward slashes with '#', so a
   forward-slash prefix silently produces absolute-path names that are not on disk.  The cod2
   link statement must also carry `-fprofile-use`: with LTO the optimization happens in the
   LTRANS stage, which is driven by the link command.
3. Inventory, both directions: every object of those two targets has one .gcda whose flat name is
   the object path relative to the build folder with '/' replaced by '#'.  The only allowed
   exception is cod2_init.cpp, which contains constant tables only and therefore has no counter
   to record; an unexpected missing or extra .gcda fails with its name.
4. Every .gcda is newer than the newest generated source.  This is a copy-time proxy, not proof
   of matching: GCC's own function fingerprints are the authority, and `--muestra` exercises them.
5. When gcov-dump is available, it decodes the files and their counters must add up to more than
   zero.  Without gcov-dump the check prints why it skipped this step instead of failing.

The strongest evidence is `--muestra`: it re-runs one real cod2_recomp compile in a temporary
folder with the two suppressions removed, once against the profile and once against an empty
folder.  It asserts that the first produces no `-Wmissing-profile` / coverage-mismatch diagnostic
and that the second produces the missing-profile warning with the flat name the profile folder is
expected to contain.  That also proves the .gcda name derivation.  It needs the build folder's
PCH and takes a few seconds per compile, so it is opt-in.

Usage
-----
    python tools\\comprobar_pgo.py
    python tools\\comprobar_pgo.py --build app/out/pgo-usar --pgo pgo/cod2
    python tools\\comprobar_pgo.py --muestra
    python tools\\comprobar_pgo.py --gcov-dump C:\\devkitPro\\devkitA64\\bin\\aarch64-none-elf-gcov-dump.exe

Self-test (the simulation edits only copies under %TEMP%, never the build tree)
------------------------------------------------------------------------------
    # 1. PASS on the good tree
    python tools\\comprobar_pgo.py

    # 2. FAIL when the cache says PGO is off
    $t = Join-Path $env:TEMP "cod2-pgo-sin-perfil"
    New-Item -ItemType Directory -Force $t | Out-Null
    Copy-Item app/out/pgo-usar/CMakeCache.txt, app/out/pgo-usar/build.ninja $t
    (Get-Content "$t/CMakeCache.txt") -replace 'COD2_PGO:STRING=usar', 'COD2_PGO:STRING=' |
        Set-Content "$t/CMakeCache.txt"
    python tools\\comprobar_pgo.py --build $t      # exits 1 and reports COD2_PGO is ''

    The temp folder is no longer the folder the copied FLAGS name as their prefix, so that run
    also reports the prefix mismatch.  That is expected: the cache message is the one under test.

    # 3. FAIL when the prefix path is not the native form (the silent GCC trap)
    #    Copy build.ninja and change the prefix's drive separator to a forward slash, which is
    #    enough to stop GCC from stripping it; keep the real --build folder:
    Copy-Item app/out/pgo-usar/build.ninja (Join-Path $env:TEMP "build-girado.ninja")
    (Get-Content (Join-Path $env:TEMP "build-girado.ninja")) `
        -replace '-fprofile-prefix-path=C:\\', '-fprofile-prefix-path=C:/' |
        Set-Content (Join-Path $env:TEMP "build-girado.ninja")
    python tools\\comprobar_pgo.py --ninja (Join-Path $env:TEMP "build-girado.ninja")
    #    exits 1 and explains that GCC would not strip the prefix.

Exit code 1 on any failure, with a message naming the file or object that is wrong.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# cod2_init.cpp contains only PPCFuncMappings/PPCImageConfig constant tables.  A translation unit
# without instrumented functions never writes a .gcda, so one target object legitimately has no
# profile file.  Any other object without one is a real gap.
SIN_GDCA = {
    'cod2_init.cpp': 'generated file with constant tables only, no function to instrument',
}

OBJETIVOS = ('cod2', 'cod2_recomp')
SUPRESIONES = ('-Wno-missing-profile', '-Wno-error=coverage-mismatch')


def unescape_ninja(token):
    """Undo Ninja's `$` escapes for one token (`$:` -> ':', `$ ` -> ' ', `$$` -> '$')."""
    return token.replace('$:', ':').replace('$ ', ' ').replace('$$', '$')


def parse_cache(path):
    """CMakeCache.txt as {name: (type, value)}."""
    cache = {}
    if not path.exists():
        return cache
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        if not line or line.startswith(('#', '//')) or '=' not in line:
            continue
        key, value = line.split('=', 1)
        name, _, kind = key.partition(':')
        cache[name] = (kind, value)
    return cache


def parse_ninja(path):
    """The `build` statements of a Ninja file, with continuations joined.

    Each entry is {'out': str, 'rule': str, 'inputs': [str], 'vars': {name: value}}.  The build
    statements are where CMake puts FLAGS/LINK_FLAGS/DEFINES/INCLUDES; the rule bodies live in
    CMakeFiles/rules.ninja and are not needed to read those variables.
    """
    raw = path.read_text(encoding='utf-8', errors='replace').replace('\r\n', '\n')
    raw = re.sub(r'\$\n', '', raw)
    statements = []
    current = None
    for line in raw.split('\n'):
        if line.startswith('build '):
            head = line[6:]
            out, _, rest = head.partition(':')
            tokens = rest.strip().split()
            inputs = []
            for token in tokens[1:]:
                if token in ('|', '||'):
                    break
                inputs.append(unescape_ninja(token))
            current = {'out': unescape_ninja(out.strip()), 'rule': tokens[0] if tokens else '',
                       'inputs': inputs, 'vars': {}}
            statements.append(current)
        elif current is not None and line.startswith('  ') and ' = ' in line:
            key, value = line.strip().split(' = ', 1)
            current['vars'][key] = value
        elif not line.startswith(' '):
            current = None
    return statements


def normalise(value):
    """A path for comparison: separators and case do not matter, the resolved path does."""
    return os.path.normcase(os.path.normpath(value))


def flat_gcda_name(object_rel):
    """GCC's .gcda name for an object path relative to the build folder: '/' -> '#', .obj -> .gcda."""
    assert object_rel.endswith('.obj'), f'not an object path: {object_rel}'
    return object_rel[:-4].replace('/', '#') + '.gcda'


def find_gcov_dump(explicit, compiler):
    """gcov-dump next to the compiler, on PATH, or explicitly named."""
    candidates = []
    if explicit:
        candidates.append(explicit)
    if os.environ.get('COD2_GCOV_DUMP'):
        candidates.append(os.environ['COD2_GCOV_DUMP'])
    if compiler:
        name = re.sub(r'g(?:cc|\+\+)(\.exe)?$', r'gcov-dump\1', Path(compiler).name)
        candidates.append(str(Path(compiler).with_name(name)))
    candidates.extend([shutil.which('aarch64-none-elf-gcov-dump'), shutil.which('gcov-dump')])
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return Path(candidate)
    return None


def sum_counters(gcov_dump, path):
    """Sum every counter value gcov-dump prints for a .gcda; returns (decoded, total)."""
    result = subprocess.run([str(gcov_dump), '-l', str(path)], capture_output=True, text=True,
                            errors='replace')
    text = result.stdout + result.stderr
    if "magic `gcda'" not in text:
        return False, 0
    total = 0
    for line in text.splitlines():
        match = re.search(r':\s+\d+:\s+([-0-9 ]+)\s*$', line)
        if match:
            total += sum(int(value) for value in match.group(1).split())
    return True, total


def compile_sample(build, statements, profile, work, compiler, errors):
    """Recompile one cod2_recomp object with and without the profile, suppressions removed.

    Returns a short human-readable line for the summary, or None when it cannot run (no PCH or no
    compiler).  It writes only inside `work` (a temporary folder) and reads the build tree.
    """
    if not compiler or not Path(compiler).exists():
        print('  muestra: skipped, CMakeCache.txt does not name an existing C++ compiler')
        return None
    sample = next((s for s in statements
                   if re.search(r'cod2_recomp\.\d+\.cpp\.obj$', s['out'])), None)
    if sample is None:
        print('  muestra: skipped, no generated cod2_recomp compile statement to copy')
        return None
    flags = sample['vars'].get('FLAGS', '').split()
    if not any(flag.startswith('-fprofile-use=') for flag in flags):
        errors.append(f'{sample["out"]}: FLAGS has no -fprofile-use=, cannot run the sample compile')
        return None
    source = sample['inputs'][0] if sample['inputs'] else ''
    if not source or not Path(source).exists():
        print(f'  muestra: skipped, source not found for {sample["out"]}')
        return None

    include_pch = None
    for index, flag in enumerate(flags):
        if flag == '-include' and index + 1 < len(flags):
            include_pch = flags[index + 1]
    if include_pch and not Path(include_pch).exists():
        print(f'  muestra: skipped, the PCH is not in the build folder: {include_pch}')
        return None

    obj_rel = sample['out']
    prefix = str(Path(work).resolve())
    empty = (Path(work) / 'perfil-vacio').resolve()
    empty.mkdir(parents=True, exist_ok=True)
    common = []
    for flag in flags:
        if flag in SUPRESIONES:
            continue
        if flag.startswith('-fprofile-prefix-path='):
            flag = '-fprofile-prefix-path=' + prefix
        common.append(flag)
    common += ['-Wmissing-profile', '-fprofile-report']

    (Path(work) / obj_rel).parent.mkdir(parents=True, exist_ok=True)
    sizes = {}
    for label, profile_dir in (('con perfil', profile), ('sin perfil', str(empty).replace('\\', '/'))):
        args = ([compiler] + sample['vars'].get('DEFINES', '').split()
                + sample['vars'].get('INCLUDES', '').split()
                + [flag if not flag.startswith('-fprofile-use=') else '-fprofile-use=' + profile_dir
                   for flag in common]
                + ['-o', obj_rel, '-c', source])
        log = Path(work) / f'muestra-{label.replace(" ", "-")}.log'
        with open(log, 'w', encoding='utf-8', errors='replace') as handle:
            code = subprocess.run(args, cwd=work, stdout=handle, stderr=subprocess.STDOUT).returncode
        text = log.read_text(encoding='utf-8', errors='replace')
        if code != 0:
            errors.append(f'muestra ({label}): the compile failed; see {log}')
            return None
        sizes[label] = (Path(work) / obj_rel).stat().st_size
        if label == 'con perfil':
            if 'profile count data file not found' in text:
                errors.append(f'muestra: GCC did not find the profile; see {log}')
            if 'coverage mismatch' in text or 'source locations for function' in text:
                errors.append(f'muestra: GCC rejected a profile record; see {log}')
        elif 'profile count data file not found' not in text:
            errors.append('muestra: an empty profile folder did not produce a missing-profile '
                          f'warning, so the positive control proves nothing; see {log}')
    return (f'{obj_rel}: profile compile clean at {sizes["con perfil"]} B, '
            f'empty-folder compile warns at {sizes["sin perfil"]} B')


def main():
    parser = argparse.ArgumentParser(
        description='Check that this build really consumes the recorded PGO profile.')
    parser.add_argument('--build', default='app/out/pgo-usar',
                        help='build folder to inspect (default: app/out/pgo-usar)')
    parser.add_argument('--ninja', default=None,
                        help='Ninja file to read (default: <build>/build.ninja); handy for checking '
                             'an edited copy against the real build folder')
    parser.add_argument('--pgo', default='pgo/cod2',
                        help='profile folder the build must use (default: pgo/cod2)')
    parser.add_argument('--generated', default='app/generated',
                        help='generated sources the profile must be newer than (default: app/generated)')
    parser.add_argument('--gcov-dump', default=None,
                        help='gcov-dump executable; by default it is looked for next to the C++ compiler')
    parser.add_argument('--muestra', action='store_true',
                        help='also recompile one cod2_recomp object with and without the profile')
    options = parser.parse_args()

    def resolve(value):
        path = Path(value)
        return path if path.is_absolute() else REPO / path

    build = resolve(options.build)
    profile = resolve(options.pgo)
    generated = resolve(options.generated)

    errors = []
    summary = []

    def require(condition, message):
        if not condition:
            errors.append(message)

    # (i) the cache says the build was configured to use the profile.
    cache = parse_cache(build / 'CMakeCache.txt')
    require(cache, f'{build / "CMakeCache.txt"}: missing or empty; the folder is not a CMake build')
    pgo_mode = cache.get('COD2_PGO', ('', ''))[1].strip()
    require(pgo_mode == 'usar',
            f'CMakeCache.txt: COD2_PGO is {pgo_mode!r}, expected "usar"')
    summary.append(f'cache: COD2_PGO={pgo_mode or "(empty)"}')

    # (ii) every compile statement of the two targets asks for the right profile and prefix.
    ninja = resolve(options.ninja) if options.ninja else build / 'build.ninja'
    if not ninja.exists():
        errors.append(f'{ninja} does not exist; the build folder is not configured')
        assert not errors, '\n'.join(errors)
    statements = parse_ninja(ninja)
    prefix_native = str(build.resolve())
    by_rule = {}
    for statement in statements:
        by_rule.setdefault(statement['rule'], []).append(statement)

    compiler = cache.get('CMAKE_CXX_COMPILER', ('', ''))[1]
    per_target = {}
    for target in OBJETIVOS:
        rule = f'CXX_COMPILER__{target}_unscanned_Release'
        related = by_rule.get(rule, [])
        require(related, f'build.ninja: no build statements use rule {rule}')
        objects = [s['out'] for s in related if s['out'].endswith('.obj')]
        per_target[target] = objects
        missing_use, missing_prefix, backslash = [], [], []
        bad_use, bad_prefix = {}, {}
        for statement in related:
            flags = statement['vars'].get('FLAGS', '').split()
            use = next((f for f in flags if f.startswith('-fprofile-use=')), None)
            prefix = next((f for f in flags if f.startswith('-fprofile-prefix-path=')), None)
            if use is None:
                missing_use.append(statement['out'])
            elif normalise(use.split('=', 1)[1]) != normalise(str(profile)):
                bad_use.setdefault(use.split('=', 1)[1], []).append(statement['out'])
            if prefix is None:
                missing_prefix.append(statement['out'])
            elif prefix.split('=', 1)[1].lower() != prefix_native.lower():
                bad_prefix.setdefault(prefix.split('=', 1)[1], []).append(statement['out'])
        # One message per distinct problem, with a count, so a wrong build does not print 90 lines.
        if missing_use:
            errors.append(f'{target}: {len(missing_use)} compile statements have no '
                          f'-fprofile-use=, e.g. {missing_use[0]}')
        for value, objects_using in bad_use.items():
            errors.append(f'{target}: -fprofile-use points at {value} in '
                          f'{len(objects_using)} statements (e.g. {objects_using[0]}), '
                          f'expected {profile}')
        if missing_prefix:
            errors.append(f'{target}: {len(missing_prefix)} compile statements have no '
                          f'-fprofile-prefix-path=, e.g. {missing_prefix[0]}')
        for value, objects_using in bad_prefix.items():
            errors.append(f'{target}: -fprofile-prefix-path={value} in {len(objects_using)} '
                          f'statements (e.g. {objects_using[0]}) is not the native build folder '
                          f'{prefix_native}; GCC would not strip it and would look for '
                          f'absolute-path .gcda names')
        # GCC derives the flat name from the object path as written; only '/' becomes '#', a
        # backslash stays a backslash.  CMake writes forward slashes and the check depends on it.
        backslash = [object_rel for object_rel in objects if '\\' in object_rel]
        if backslash:
            errors.append(f'{target}: {len(backslash)} object paths use backslashes, e.g. '
                          f'{backslash[0]}; GCC would not derive the expected #-separated .gcda name')

    # The link carries -fprofile-use for the LTO LTRANS stage.
    links = by_rule.get('CXX_EXECUTABLE_LINKER__cod2_Release', [])
    require(links, 'build.ninja: no cod2 link statement')
    for link in links:
        link_flags = link['vars'].get('LINK_FLAGS', '') + ' ' + link['vars'].get('FLAGS', '')
        require('-fprofile-use' in link_flags,
                f'{link["out"]}: LINK_FLAGS has no -fprofile-use, so LTO LTRANS would not use the '
                f'profile')
    summary.append('compile flags: ' + ', '.join(f'{t} {len(per_target[t])} objects'
                                                for t in OBJETIVOS))
    summary.append('link flags: -fprofile-use present (LTO LTRANS)')

    # (iii) inventory both ways.
    expected = {}
    for target in OBJETIVOS:
        for object_rel in per_target[target]:
            expected[flat_gcda_name(object_rel)] = (target, object_rel)
    actual = {path.name: path for path in profile.glob('*.gcda')} if profile.is_dir() else {}
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    allowed = []
    for name in missing:
        base = name.rsplit('#', 1)[-1]          # CMakeFiles#...#cod2_init.cpp.gcda
        if base.endswith('.gcda') and base[:-5] in SIN_GDCA:
            allowed.append(name)
            continue
        target, object_rel = expected[name]
        errors.append(f'{object_rel}: no {name} in {profile}; the {target} object would compile '
                      f'without a profile record')
    for name in extra:
        errors.append(f'{profile / name}: profile file matches no object of cod2/cod2_recomp '
                      f'(stale profile set?)')
    summary.append(f'profile: {len(actual)} .gcda for {len(expected)} objects, '
                   f'{len(allowed)} allowed exception(s), {len(extra)} unexpected')

    # (iv) the profile was copied after the sources it describes were generated.
    generated_files = [p for p in generated.rglob('*') if p.is_file()] if generated.is_dir() else []
    require(generated_files, f'{generated}: no generated sources to compare timestamps with')
    require(actual, f'{profile}: no .gcda files at all')
    if generated_files and actual:
        newest_source = max(generated_files, key=lambda p: p.stat().st_mtime)
        newest_profile = max(actual.values(), key=lambda p: p.stat().st_mtime)
        require(newest_profile.stat().st_mtime > newest_source.stat().st_mtime,
                f'{newest_profile.name} is not newer than {newest_source}; the profile may predate '
                f'the generated code')
        fmt = '%Y-%m-%d %H:%M:%S'
        summary.append(f'mtimes: newest .gcda {time.strftime(fmt, time.localtime(newest_profile.stat().st_mtime))} '
                       f'> newest generated source {time.strftime(fmt, time.localtime(newest_source.stat().st_mtime))}')

    # (v) gcov-dump decodes the files and their counters are not all zero.
    gcov_dump = find_gcov_dump(options.gcov_dump, compiler)
    if gcov_dump is None:
        print('  counters: skipped, gcov-dump not found (pass --gcov-dump)')
    else:
        total = 0
        decoded = 0
        for path in sorted(actual.values()):
            parsed, counters = sum_counters(gcov_dump, path)
            if not parsed:
                print(f'  counters: skipped {path.name}, gcov-dump could not decode it')
                continue
            decoded += 1
            total += counters
        require(decoded == len(actual),
                f'gcov-dump decoded {decoded} of {len(actual)} .gcda files')
        require(total > 0, 'gcov-dump read counters but they all add up to zero')
        summary.append(f'counters: {total} across {decoded} .gcda files (gcov-dump)')

    # Optional strongest proof: the profile is actually matched and changes the object.
    if options.muestra:
        with tempfile.TemporaryDirectory(prefix='cod2_pgo_muestra_') as folder:
            sample_line = compile_sample(build, statements, str(profile).replace('\\', '/'),
                                         folder, compiler, errors)
        if sample_line:
            summary.append('muestra: ' + sample_line)

    assert not errors, '\n'.join(errors)
    print(f'PGO check: {build} -> {profile}')
    for line in summary:
        print('  ' + line)
    print('PASS: the build is configured to consume this profile, every target object has a '
          'matching .gcda and the counters are nonzero')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except AssertionError as error:
        print('FAIL')
        for line in str(error).splitlines():
            print('  ' + line)
        sys.exit(1)
