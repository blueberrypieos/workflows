# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 The Blueberry Pie OS Authors
import subprocess

import pytest

AT = 'AT_FDCWD</work/src>'
OPEN = 'openat(' + AT + ', "a.h", O_RDONLY) = 3</work/src/a.h>'
FIELDS = ('openat', AT + ', "a.h", O_RDONLY', '3', '/work/src/a.h')


@pytest.mark.parametrize('lines,expected', [
    (['10<cc> ' + OPEN, '11<cc> ' + OPEN], [('10', 'cc') + FIELDS, ('11', 'cc') + FIELDS]),
    (['10<cc> openat(' + AT + ', "a.h", O_RDONLY <unfinished ...>', '11<ld> ' + OPEN,
      '10<cc> <... openat resumed>) = 3</work/src/a.h>'], [('11', 'ld') + FIELDS, ('10', 'cc') + FIELDS]),
    (['10<sh> execve("/usr/bin/cc", ["cc"], 0x1 /* 9 vars */ <unfinished ...>', '10<cc> <... execve resumed>) = 0'],
     [('10', 'sh', 'execve', '"/usr/bin/cc", ["cc"], 0x1 /* 9 vars */', '0', None)]),
    (['10<a> b> ' + OPEN], [('10', 'a> b') + FIELDS]),
    (['10<a>b> ' + OPEN], [('10', 'a>b') + FIELDS]),
    (['10<sort> ???(11<cc> ' + OPEN], [('10', 'sort> ???(11<cc') + FIELDS]),
    (['10<cc> access("x", R_OK) = 0', '10<cc> clone(flags) = 12 (0xc)'],
     [('10', 'cc', 'access', '"x", R_OK', '0', None), ('10', 'cc', 'clone', 'flags', '12', None)]),
    (['10<cc> rename("d> <... openat resumed>/../x", "/work/src/x") = 0', '10<cc> ' + OPEN], [('10', 'cc') + FIELDS]),
    (['', '10<cc> +++ exited with 0 +++', '10<cc> <... openat resumed>) = 3'], []),
])
def test_events(tool, lines, expected):
    trace = tool('trace')
    assert list(trace['events'](line + '\n' for line in lines)) == expected


def compressed(path, text):
    path.write_bytes(subprocess.run(['zstd', '-q', '-1'], input=text, capture_output=True, check=True).stdout)


def test_trace_lines(tool, tmp_path):
    trace = tool('trace')
    log = tmp_path / 'trace.log.zst'
    compressed(log, b'one\ntwo \xff\n')
    assert list(trace['trace_lines'](str(log))) == ['one\n', 'two \ufffd\n']


@pytest.mark.parametrize('damage', ['cut', 'empty', 'missing', 'text', 'nothing', 'torn'])
def test_incomplete_trace_is_refused(tool, tmp_path, damage):
    trace = tool('trace')
    log = tmp_path / 'trace.log.zst'
    if damage == 'cut':
        compressed(log, bytes(range(256)) * 4000)
        log.write_bytes(log.read_bytes()[:-3])
    elif damage == 'empty':
        log.write_bytes(b'')
    elif damage == 'nothing':
        compressed(log, b'')
    elif damage == 'torn':
        compressed(log, ('10<cc> ' + OPEN + '\n10<cc> openat(').encode())
    elif damage == 'text':
        log.write_text('10<cc> ' + OPEN + '\n')
    with pytest.raises(SystemExit, match='trace the build again'):
        list(trace['trace_lines'](str(log)))
