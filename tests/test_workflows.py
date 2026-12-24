# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 The Blueberry Pie OS Authors
import os
import re
import shlex
import shutil
import subprocess
import textwrap

import pytest

from conftest import TOOLS
from pielib import root


def test_source_job_installs_python_debian():
    workflow = (TOOLS.parent / '.github/workflows/build.yml').read_text()
    source = workflow.split('\n  source:\n', 1)[1].split('\n  binary:\n', 1)[0]
    install = source.split('apt-get install', 1)[1].split('\n\n', 1)[0]
    assert 'python3-debian' in shlex.split(install)


def source_submodule_script():
    workflow = (TOOLS.parent / '.github/workflows/build.yml').read_text()
    source = workflow.split('\n  source:\n', 1)[1].split('\n  binary:\n', 1)[0]
    checkout = next(step for step in source.split('\n      - ')
                    if 'uses: actions/checkout@' in step and 'repository:' not in step)
    submodules = next(step for step in source.split('\n      - ') if step.startswith('name: Submodules\n'))
    assert 'fetch-depth: 0' in checkout
    assert 'submodules:' not in checkout
    assert source.index(checkout) < source.index(submodules) < source.index('name: Source package')
    return textwrap.dedent(submodules.split('run: |\n', 1)[1])


@pytest.mark.skipif(not shutil.which('gbp'), reason='needs git-buildpackage')
@pytest.mark.parametrize('source_format, gbp_conf, with_submodules, fetched', [
    ('3.0 (native)', None, False, False),
    ('3.0 (native)', None, True, True),
    ('3.0 (native)', 'no section\n', True, True),
    ('3.0 (native)\n ', None, True, True),
    ('3.0 (quilt)', '[DEFAULT]\nupstream-tree = SLOPPY\n', True, True),
    ('3.0 (quilt)', '[buildpackage]\nupstream-tree = sloppy\n', True, True),
    ('3.0 (quilt)', '[DEFAULT]\nupstream-tree = TAG\n', True, False),
    ('3.0 (quilt)', None, True, False),
])
def test_source_submodules_are_shallow_pinned_and_exported(tool, tmp_path, source_format, gbp_conf,
                                                           with_submodules, fetched):
    env = dict(os.environ, GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1',
               GIT_ALLOW_PROTOCOL='file', GIT_TERMINAL_PROMPT='0',
               GIT_AUTHOR_NAME='Maxwell', GIT_AUTHOR_EMAIL='Maxwell',
               GIT_COMMITTER_NAME='Maxwell', GIT_COMMITTER_EMAIL='Maxwell')

    def git(repo, *args):
        return subprocess.run(['git', *args], cwd=repo, env=env, check=True,
                              text=True, capture_output=True).stdout.strip()

    def init(name):
        repo = tmp_path / name
        repo.mkdir()
        git(repo, 'init', '--quiet', '--initial-branch=main')
        return repo

    def commit(repo, name, text):
        (repo / name).write_text(text)
        git(repo, 'add', '.')
        git(repo, 'commit', '--quiet', '-m', 'Update source')
        return git(repo, 'rev-parse', 'HEAD')

    project = init('project')
    (project / 'debian').mkdir()
    (project / 'debian/copyright').write_text(
        'Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/\n\n'
        'Files: *\nCopyright: Test authors\nLicense: BSD-2-Clause\n')
    (project / 'debian/source').mkdir()
    (project / 'debian/source/format').write_text(source_format + '\n')
    if gbp_conf:
        (project / 'debian/gbp.conf').write_text(gbp_conf)
    (project / '.gbp.conf').write_text('[DEFAULT]\nupstream-tree = %s\n' % ('TAG' if fetched else 'SLOPPY'))
    commit(project, 'README', 'Project source\n')
    if with_submodules:
        nested = init('nested')
        commit(nested, 'nested.h', 'Old nested source\n')
        nested_pin = commit(nested, 'nested.h', 'Pinned nested source\n')
        dependency = init('dependency')
        commit(dependency, 'required.c', 'Old source\n')
        git(dependency, 'submodule', 'add', '--quiet', nested.as_uri(), 'nested')
        dependency_pin = commit(dependency, 'required.c', 'Pinned source\n')
        git(project, 'submodule', 'add', '--quiet', dependency.as_uri(), 'src/dependency')
        git(project, 'commit', '--quiet', '-am', 'Pin dependencies')
        commit(nested, 'nested.h', 'Newer unpinned nested source\n')
        commit(dependency, 'required.c', 'Newer unpinned source\n')
        if not fetched:
            shutil.rmtree(dependency)

    checkout = tmp_path / 'checkout'
    git(tmp_path, 'clone', '--quiet', project.as_uri(), str(checkout))
    if with_submodules:
        assert not (checkout / 'src/dependency/.git').exists()
    subprocess.run(['bash', '-e', '-c', source_submodule_script()], cwd=checkout, env=env,
                   check=True, text=True, capture_output=True)

    if with_submodules and not fetched:
        assert not (checkout / 'src/dependency/.git').exists()
        assert git(checkout, 'status', '--porcelain') == ''
        return
    if with_submodules:
        for path, pin in [('src/dependency', dependency_pin), ('src/dependency/nested', nested_pin)]:
            assert git(checkout / path, 'rev-parse', 'HEAD') == pin
            assert git(checkout / path, 'rev-parse', '--is-shallow-repository') == 'true'
            assert git(checkout / path, 'rev-list', '--count', 'HEAD') == '1'
    exported = tmp_path / 'source'
    tool('source')['assemble'](str(checkout), str(exported), False)
    assert (exported / 'README').read_text() == 'Project source\n'
    if with_submodules:
        assert (exported / 'src/dependency/required.c').read_text() == 'Pinned source\n'
        assert (exported / 'src/dependency/nested/nested.h').read_text() == 'Pinned nested source\n'


def test_dependency_locks_are_retained_in_binary_artifact():
    workflow = (TOOLS.parent / '.github/workflows/build.yml').read_text()
    binary = workflow.split('\n  binary:\n', 1)[1]
    assert 'python3 .workflows/tools/pie-cross-record /usr/share/pietoolchain/pie-cross-deps' in binary
    assert 'python3 .workflows/tools/pie-cross-record --build-dep' in binary
    assert 'cp /build/cross-deps/base.lock /build/cross-deps/cross-deps.lock "$GITHUB_WORKSPACE/dist/.cross-deps/"' in binary
    artifact = binary.split('uses: actions/upload-artifact@', 1)[1]
    assert 'path: dist/' in artifact
    assert 'include-hidden-files: true' in artifact


def test_binary_job_adds_the_host_suite_with_the_recipe_preferences(tmp_path):
    workflow = (TOOLS.parent / '.github/workflows/build.yml').read_text()
    binary = workflow.split('\n  binary:\n', 1)[1]
    step = next(step for step in binary.split('\n      - ') if step.startswith("name: The ports' repository"))
    script = step.split('run: |\n', 1)[1].split('\n\n', 1)[0]
    command, update = script[script.index('set -- $REPO'):].strip().rsplit('\n', 1)
    assert update.strip() == 'apt-get update --error-on=any'
    ubuntu = next(step for step in binary.split('\n      - ') if step.startswith('name: Host packages'))
    assert "'Suites: resolute resolute-updates resolute-security'" in ubuntu
    assert '/etc/apt/sources.list.d/ubuntu.sources' in ubuntu
    command = command.replace('/etc/apt', str(tmp_path))
    env = dict(os.environ, REPO='https://blueberrypieos.com/apt blueberry-pie-os', COMPONENTS='core community extra')
    preferences = tmp_path / '.workflows/tools/root-recipe/ports.pref'
    preferences.parent.mkdir(parents=True)
    for name in ('sources.list.d', 'preferences.d'):
        (tmp_path / name).mkdir()
    def run():
        return subprocess.run(['sh', '-ec', command], cwd=tmp_path, env=env, stderr=subprocess.DEVNULL).returncode
    assert run() != 0
    preferences.write_bytes((TOOLS / 'root-recipe/ports.pref').read_bytes())
    assert run() == 0
    assert min(file.name for file in (tmp_path / 'sources.list.d').iterdir()) > 'ubuntu.sources'
    assert (tmp_path / 'preferences.d/ports.pref').read_bytes() == preferences.read_bytes()
    assert (tmp_path / 'sources.list.d/zz-ports.sources').read_text() == root.final_sources(root.Recipe(root.DEFAULT_RECIPE))[1]
    assert (tmp_path / 'sources.list.d/zz-ports-host.sources').read_text() == (
        'Types: deb\nURIs: https://blueberrypieos.com/apt\nSuites: resolute\nComponents: main\n'
        'Architectures: amd64\nSigned-By: /usr/share/keyrings/ports.gpg\n')


def test_binary_job_checks_out_only_workflow_tools():
    workflow = (TOOLS.parent / '.github/workflows/build.yml').read_text()
    source, binary = workflow.split('\n  source:\n', 1)[1].split('\n  binary:\n', 1)
    checkouts = [step for step in binary.split('\n      - ') if 'uses: actions/checkout@' in step]
    assert len(checkouts) == 1
    checkout = checkouts[0]
    action = 'uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1'
    assert action in source and action in checkout
    for setting in ('repository: blueberrypieos/workflows', 'ref: ${{ env.WORKFLOWS_REF }}',
                    'path: .workflows', 'persist-credentials: false', 'sparse-checkout: tools/'):
        assert setting in checkout
    install = binary.split('apt-get install', 1)[1].split('\n\n', 1)[0]
    assert 'git' in shlex.split(install)
    assert binary.index(action) < binary.index('name: Build dependencies')
    assert 'raw.githubusercontent.com' not in binary


@pytest.mark.skipif(os.environ.get('GITHUB_ACTIONS') != 'true' and not os.environ.get('PIE_TEST_TAGS'),
                    reason='needs the release tags; CI fetches them')
def test_workflows_ref_names_the_tag_with_these_tools():
    root = TOOLS.parent

    def git(*args):
        return subprocess.run(['git', *args], cwd=root, check=True,
                              text=True, capture_output=True).stdout.strip()

    workflow = (root / '.github/workflows/build.yml').read_text()
    ref = re.search(r'^  WORKFLOWS_REF: (\S+)$', workflow, re.M).group(1)
    tagged = git('tag', '--points-at', 'HEAD', '--list', 'v[0-9]*').split()
    if tagged:
        assert ref in tagged, 'WORKFLOWS_REF is %s on a commit tagged %s' % (ref, ' '.join(tagged))
        return
    tags = git('tag', '--merged', 'HEAD', '--sort=-v:refname', '--list', 'v[0-9]*').split()
    assert tags, 'no release tags in this checkout'
    newest = tags[0]
    following = 'v%d' % (int(re.match(r'v(\d+)', newest).group(1)) + 1)
    unref = re.compile(r'^  WORKFLOWS_REF: .*$', re.M)

    def shown(rev, path):
        out = subprocess.run(['git', 'show', '%s:%s' % (rev, path)], cwd=root,
                             text=True, capture_output=True)
        return unref.sub('', out.stdout) if out.returncode == 0 else None

    same = subprocess.run(['git', 'diff', '--quiet', newest, 'HEAD', '--', 'tools'],
                          cwd=root).returncode == 0
    for name in ('build.yml', 'attest.yml', 'release.yml'):
        path = '.github/workflows/' + name
        same = same and shown(newest, path) == shown('HEAD', path)
    assert ref == following or (same and ref == newest), \
        'WORKFLOWS_REF is %s; the tools and workflows %s %s, so it must be %s' % (
            ref, 'match' if same else 'differ from', newest,
            '%s or %s' % (newest, following) if same else following)
