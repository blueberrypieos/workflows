# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 The Blueberry Pie OS Authors
import json
import os
import shlex
import shutil
import subprocess

import pytest

MEMBERS = {'read.h': '-', 'later.h': '-', 'patched.c': '-', 'unused.c': '-', 'link.h': 'l', 'other.h': 'l'}


@pytest.fixture
def build(tool, monkeypatch, tmp_path):
    trace = tool('trace')
    namespace = trace['run_trace'].__globals__
    root = tmp_path / 'root'
    src = root / 'work/trace-test/src'
    (src / 'debian/patches').mkdir(parents=True)
    for name, kind in MEMBERS.items():
        if kind != 'l':
            (src / name).write_text(name + '\n')
    (src / 'link.h').symlink_to('read.h')
    (src / 'other.h').symlink_to('unused.c')
    (src / 'debian/patches/series').write_text('# comment\nfix.patch\n')
    (src / 'debian/patches/fix.patch').write_text('--- a/patched.c\n+++ b/patched.c\n+++ b/missing.c\n')
    (src.parent / 'test.deb').write_bytes(b'deb')
    dsc = tmp_path / 'test.dsc'
    dsc.write_text('source package')
    out = tmp_path / "out 'put"
    monkeypatch.setitem(namespace, 'dsc_fields', lambda path: ('test', '1', []))
    monkeypatch.setitem(namespace, 'sudo', lambda *args, **kw: None)
    monkeypatch.setitem(namespace, 'tree_state', lambda path: {})
    monkeypatch.setitem(namespace, 'orig_members', lambda *args: (dict(MEMBERS), []))
    monkeypatch.setitem(namespace, 'collected_debs', lambda *args: ['test.deb'])

    def run(script, prepare=lambda: None):
        def in_root(root, unused, wrap=(), *args, **kwargs):
            if not wrap:
                return ['true']
            prepare()
            return [*wrap, 'sh', '-c', 'cd "$1" && cat read.h > /dev/null && ' + script, 'sh', str(src)]
        monkeypatch.setitem(namespace, 'in_root', in_root)
        trace['run_trace'](str(root), str(dsc), str(out), 1, True, 'test')
    return trace, run, src, out


def kept(out):
    return (out / 'kept.txt').read_text().split()


def refused(trace, out):
    assert json.loads((out / 'meta.json').read_text()).get('trace_sha256') is None
    assert not (out / 'built').exists()
    with pytest.raises(SystemExit, match='trace the build again'):
        trace['analyse'](str(out))
    assert not (out / 'kept.txt').exists()


def test_complete_trace_is_analysed_without_the_chroot(build):
    trace, run, src, out = build
    run('cat later.h > /dev/null')
    assert (out / 'built').exists()
    assert not (out / 'trace.log.zst.part').exists()
    shutil.rmtree(src)
    trace['analyse'](str(out))
    assert kept(out) == ['later.h', 'link.h', 'patched.c', 'read.h']


def test_another_trace_is_refused(build):
    trace, run, src, out = build
    run('cat later.h > /dev/null')
    log = out / 'trace.log.zst'
    lines = subprocess.run(['zstd', '-dcq', str(log)], capture_output=True, check=True).stdout.splitlines(True)
    log.write_bytes(subprocess.run(['zstd', '-q'], input=b''.join(lines[:-2]), capture_output=True, check=True).stdout)
    with pytest.raises(SystemExit, match='trace the build again'):
        trace['analyse'](str(out))
    assert not (out / 'kept.txt').exists()


@pytest.mark.parametrize('failure', ['exit 1', 'head -n 5 | "$ZSTD" "$@"; kill -KILL $$'])
def test_dead_compressor_is_refused(build, monkeypatch, tmp_path, failure):
    trace, run, src, out = build
    real, tools = shutil.which('zstd'), tmp_path / 'tools'
    tools.mkdir()
    (tools / 'zstd').write_text('#!/bin/sh\n[ "$1" != -dcq ] || exec "$ZSTD" "$@"\n' + failure + '\n')
    (tools / 'zstd').chmod(0o755)
    monkeypatch.setenv('ZSTD', real)
    monkeypatch.setenv('PATH', str(tools) + os.pathsep + os.environ['PATH'])
    with pytest.raises(SystemExit, match='not written to its end'):
        run('sleep 0.3 && cat later.h > /dev/null')
    refused(trace, out)


def test_full_disk_is_refused(build, capfd):
    trace, run, src, out = build
    with pytest.raises(SystemExit, match='not written to its end'):
        run('cat later.h > /dev/null', lambda: (out / 'trace.log.zst.part').symlink_to('/dev/full'))
    assert 'No space left on device' in capfd.readouterr().err
    assert not os.path.lexists(out / 'trace.log.zst')
    refused(trace, out)


def test_killed_strace_is_refused(build):
    trace, run, src, out = build
    with pytest.raises(SystemExit, match='the build failed'):
        run('{ kill -KILL $PPID; sleep 5; }')
    refused(trace, out)


def test_terminated_strace_traces_to_the_end(build):
    trace, run, src, out = build
    run('kill -TERM $PPID && cat later.h > /dev/null')
    trace['analyse'](str(out))
    assert 'later.h' in kept(out)


def test_killed_shell_of_the_compressor_ends_the_trace(tool, tmp_path):
    namespace = ['unshare', '--map-root-user', '--mount', '--pid', '--fork', '--mount-proc', '--kill-child']
    if subprocess.run([*namespace, 'true'], capture_output=True).returncode:
        pytest.skip('needs user namespaces')
    script = ('for p in $(cat /proc/$PPID/task/$PPID/children); do [ $p = $$ ] || kill -KILL $p; done; '
              'cat /etc/hostname > /dev/null')
    subprocess.run([*namespace, *tool('trace')['strace_command'](str(tmp_path)), 'sh', '-c', script],
                   capture_output=True, timeout=20, check=True)
    assert not (tmp_path / 'trace.log.zst').exists()


@pytest.mark.parametrize('kind', ['patch', 'series'])
def test_patches_made_by_the_build_are_recorded(build, kind):
    trace, run, src, out = build
    made = 'fix.patch' if kind == 'patch' else 'series'
    path = src / 'debian/patches' / made
    text = path.read_text()
    path.unlink()
    path.symlink_to('../build/' + made)
    run('mkdir debian/build && printf %s ' + shlex.quote(text) + ' > debian/build/' + made)
    shutil.rmtree(src)
    trace['analyse'](str(out))
    assert 'patched.c' in kept(out)


@pytest.mark.parametrize('when', ['compared', 'built'])
def test_reduced_build_cannot_change_what_is_recorded(build, monkeypatch, when):
    trace, run, src, out = build
    namespace = trace['run_trace'].__globals__
    real, states = namespace['fresh'], []

    def change():
        for name in ('link.h', 'other.h'):
            (src / name).unlink()
        (src / 'other.h').symlink_to('read.h')
        (src / 'debian/patches/fix.patch').write_text('+++ b/unused.c\n')

    def fresh(path):
        if os.path.basename(path) == 'built' and when == 'built':
            change()
        return real(path)

    def tree_state(path):
        states.append({name: os.readlink(src / name) for name in ('link.h', 'other.h')})
        if len(states) == 2 and when == 'compared':
            change()
        return states[-1]
    monkeypatch.setitem(namespace, 'fresh', fresh)
    monkeypatch.setitem(namespace, 'tree_state', tree_state)
    run('cat later.h > /dev/null')
    assert len(states) == 2
    trace['analyse'](str(out))
    assert kept(out) == ['later.h', 'link.h', 'patched.c', 'read.h']


@pytest.mark.parametrize('failed', [False, True])
def test_unreadable_patch_is_reported(build, failed):
    trace, run, src, out = build
    (src / 'debian/patches/fix.patch').unlink()
    with pytest.raises(SystemExit, match='the build failed' if failed else "a patch of the source can't be read"):
        run('false' if failed else 'true')
    assert not (out / 'built').exists()


def test_recording_links_leaves_the_access_times(build):
    trace, run, src, out = build
    run('true', lambda: [os.utime(src / name, ns=(0, 10**18), follow_symlinks=False) for name in MEMBERS])
    assert json.loads((out / 'meta.json').read_text())['atimes']['other.h'] is False
