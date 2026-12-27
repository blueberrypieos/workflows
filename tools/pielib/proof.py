# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 The Blueberry Pie OS Authors
import hashlib
import json
import os
import subprocess
import sys

PRIVATE_TMPFS = {'/tmp': '1777', '/var/tmp': '1777', '/run': '755'}

TRACE_LOG = 'trace.log.zst'


def trace_digest(trace):
    log = os.path.join(trace, TRACE_LOG)
    if not os.path.isfile(log):
        return None
    with open(log, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def complete_trace(trace, metadata):
    recorded = metadata.get('trace_sha256')
    return bool(recorded) and trace_digest(trace) == recorded


def whole_lines(trace):
    last = b''
    with subprocess.Popen(['zstd', '-dcq', '--', os.path.join(trace, TRACE_LOG)], stdout=subprocess.PIPE) as process:
        for block in iter(lambda: process.stdout.read(1 << 20), b''):
            last = block
    return process.returncode == 0 and last.endswith(b'\n')


def require_complete_trace(traces):
    for trace in traces:
        with open(os.path.join(trace, 'meta.json')) as stream:
            metadata = json.load(stream)
        if not complete_trace(trace, metadata) or not whole_lines(trace):
            sys.exit('pie-prove: %s has no complete %s; trace the build again' % (trace, TRACE_LOG))


def require_private_tmpfs(traces):
    for trace in traces:
        try:
            with open(os.path.join(trace, 'meta.json')) as stream:
                metadata = json.load(stream)
        except (OSError, ValueError):
            metadata = None
        if not isinstance(metadata, dict) or metadata.get('private_tmpfs') != PRIVATE_TMPFS:
            sys.exit('pie-prove: %s does not record private mounts on /tmp, /var/tmp and /run; '
                     'rebuild it without PIE_PROVE_CHECK_ONLY or PIE_PROVE_RESUME' % trace)
