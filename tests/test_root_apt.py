# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 The Blueberry Pie OS Authors
from email.utils import formatdate
import hashlib
import re
import shutil
import subprocess

import pytest

from pielib import root

PIE = 'https://blueberrypieos.com/apt'


def paragraph(name, version, extra='', arch='amd64', content=b'P'):
    return ('Package: %s\nVersion: %s\nArchitecture: %s\nMaintainer: Test <test@invalid>\n%sFilename: %s.deb\n'
            'Size: 1\nSHA256: %s\nDescription: Test package\n\n'
            % (name, version, arch, extra, name, hashlib.sha256(content).hexdigest()))


def sq(directory, *args):
    subprocess.run(['sq', '--home=none', *args], cwd=directory, capture_output=True, check=True)


def publish(archive, origin, suite, components, architecture, packages, codename='resolute'):
    dist = archive / 'dists' / suite
    lines = []
    for component in components:
        index = dist / component / ('binary-' + architecture) / 'Packages'
        index.parent.mkdir(parents=True)
        index.write_text(packages if component == components[0] else '')
        data = index.read_bytes()
        lines.append(' %s %d %s\n' % (hashlib.sha256(data).hexdigest(), len(data), index.relative_to(dist)))
    (dist / 'Release').write_text(
        'Origin: %s\nLabel: %s\nSuite: %s\nCodename: %s\nArchitectures: %s\nComponents: %s\n'
        'Date: %s\nSHA256:\n%s'
        % (origin, origin, suite, codename, architecture, ' '.join(components), formatdate(usegmt=True), ''.join(lines)))
    sq(archive.parent, 'sign', '--signer-file', 'test.key', '--cleartext', '--output', dist / 'InRelease', dist / 'Release')


def write_sources(tmp_path):
    recipe = root.Recipe(root.DEFAULT_RECIPE)
    directory = tmp_path / 'root/etc/apt'
    key = str(tmp_path / 'test.asc')
    ubuntu = 'https://snapshot.ubuntu.com/ubuntu/' + recipe.data['ubuntu_snapshot']
    for name, text in zip(('sources.list', 'sources.list.d/ports.sources'), root.final_sources(recipe)):
        text = re.sub(r'signed-by=\S+\]', 'signed-by=' + key + ']', re.sub(r'Signed-By: .*', 'Signed-By: ' + key, text))
        (directory / name).write_text(text.replace(ubuntu, (tmp_path / 'ubuntu').as_uri())
                                      .replace(PIE, (tmp_path / 'pie').as_uri()))
    (directory / 'preferences.d/ports.pref').write_bytes(recipe.preferences)


@pytest.fixture
def apt(tmp_path):
    if shutil.which('apt-get') is None:
        pytest.skip('needs apt')
    sq(tmp_path, 'key', 'generate', '--own-key', '--name', 'Test', '--without-password',
       '--output', 'test.key', '--rev-cert', 'test.rev')
    sq(tmp_path, 'keyring', 'filter', '--experimental', '--to-cert', '--output', 'test.asc', 'test.key')
    ubuntu, pie = tmp_path / 'ubuntu', tmp_path / 'pie'
    for suite in ('resolute', 'resolute-updates', 'resolute-security'):
        publish(ubuntu, 'Ubuntu', suite, ['main', 'universe'], 'amd64',
                paragraph('cmake', '4.2', content=b'U') + paragraph('apt', '3.2')
                + paragraph('ca-certificates', '20270101', 'Depends: openssl\n', arch='all')
                + paragraph('icon-theme', '0.18-2', arch='all')
                + paragraph('ubuntu-fonts', '9', 'Provides: font-pack\n', arch='all') if suite == 'resolute' else '')
    publish(pie, 'Other', 'resolute', ['main'], 'amd64',
            paragraph('qt6-host', '6.12.1', 'Multi-Arch: foreign\nDepends: cmake\nProvides: host-tool (= 12)\n')
            + paragraph('qt6-host', '6.12.0') + paragraph('pie-only', '1')
            + paragraph('cmake', '4.2') + paragraph('cmake', '99') + paragraph('apt', '99')
            + paragraph('later-tool', '1', 'Multi-Arch: foreign\nDepends: pie-only\n')
            + paragraph('pietoolchain-host', '99', 'Depends: cmake\n') + paragraph('pietoolchain-sdk', '99', arch='all'),
            codename='stable')
    publish(pie, 'PIE', 'blueberry-pie-os', ['core', 'community', 'extra'], 'darwin-arm64',
            paragraph('zlib-dev', '1.4', arch='darwin-arm64')
            + paragraph('ca-certificates', '20260816', arch='darwin-arm64')
            + paragraph('icon-theme', '0.18+ds1-1', arch='darwin-arm64') + paragraph('cmake', '98')
            + paragraph('libgui', '1', 'Depends: ca-certificates, icon-theme (>= 0.18+ds1-1)\n', arch='darwin-arm64'),
            codename='blueberry-pie-os')
    (ubuntu / 'cmake.deb').write_bytes(b'U')
    (pie / 'cmake.deb').write_bytes(b'P')
    top = tmp_path / 'root'
    for directory in ('etc/apt/sources.list.d', 'etc/apt/preferences.d', 'etc/apt/apt.conf.d', 'var/lib/dpkg',
                      'var/lib/apt/lists/partial', 'var/cache/apt/archives/partial'):
        (top / directory).mkdir(parents=True)
    write_sources(tmp_path)
    (top / 'var/lib/dpkg/status').write_text(''.join(
        paragraph(name, version, 'Status: install ok installed\n') for name, version in
        (('apt', '3.2'), ('pietoolchain-host', '0.3.6'))))
    config = tmp_path / 'apt.conf'
    config.write_text('Dir "%s";\nDir::State::status "%s/var/lib/dpkg/status";\nAPT::Architecture "amd64";\n'
                      'APT::Architectures { "amd64"; "darwin-arm64"; };\nDebug::NoLocking "1";\n'
                      'APT::Sandbox::User "";\nAcquire::Languages "none";\n' % (top, top))

    def run(*command, check=True):
        return subprocess.run(command, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8', 'APT_CONFIG': str(config)},
                              cwd=tmp_path, check=check, text=True, capture_output=True)
    run('apt-get', 'update', '--error-on=any')
    return run


def candidate(apt, name):
    return re.search(r'^  Candidate: (.*)$', apt('apt-cache', 'policy', name).stdout, re.M).group(1)


def simulated(apt, *arguments):
    output = apt('apt-get', '-s', '--no-install-recommends', *arguments).stdout
    return sorted(re.findall(r'^Inst (\S+) (?:\[\S+\] )?\((\S+)', output, re.M))


def test_ubuntu_wins_and_the_host_suite_fills_the_gaps(apt, tmp_path):
    assert candidate(apt, 'qt6-host') == '6.12.1'
    assert candidate(apt, 'later-tool') == '1'
    assert candidate(apt, 'cmake') == '4.2'
    assert candidate(apt, 'apt') == '3.2'
    assert candidate(apt, 'zlib-dev:darwin-arm64') == '1.4'
    apt('apt-get', 'download', 'cmake=4.2')
    assert (tmp_path / 'cmake_4.2_amd64.deb').read_bytes() == b'U'


def test_a_port_gets_any_host_package_that_it_names(apt):
    assert simulated(apt, 'satisfy', 'qt6-host (>= 6.12.1), qt6-host (<< 6.12.2~), pietoolchain-host (>= 0.3.0)') == [
        ('cmake', '4.2'), ('qt6-host', '6.12.1')]
    assert simulated(apt, 'satisfy', 'later-tool') == [('later-tool', '1'), ('pie-only', '1')]
    assert simulated(apt, 'satisfy', 'host-tool (>= 12)') == [('cmake', '4.2'), ('qt6-host', '6.12.1')]
    assert simulated(apt, 'satisfy', 'cmake') == [('cmake', '4.2')]
    assert simulated(apt, 'dist-upgrade') == []
    assert apt('apt-get', '-s', 'satisfy', 'cmake (>= 99)', check=False).returncode != 0


def test_the_target_gets_nothing_from_ubuntu(apt, tmp_path):
    status = tmp_path / 'target-status'
    status.write_text('')
    target = ('-o', 'Dir::State::status=' + str(status), '-o', 'APT::Architecture=darwin-arm64',
              '-o', 'APT::Architectures::=darwin-arm64')
    assert simulated(apt, *target, 'satisfy', 'libgui') == [
        ('ca-certificates', '20260816'), ('icon-theme', '0.18+ds1-1'), ('libgui', '1')]
    for relation in ('font-pack', 'ubuntu-fonts'):
        assert apt('apt-get', *target, '-s', 'satisfy', relation, check=False).returncode != 0
    assert simulated(apt, 'satisfy', 'icon-theme, font-pack') == [('icon-theme', '0.18-2'), ('ubuntu-fonts', '9')]


def test_the_toolchain_keeps_its_pinned_version(apt):
    for relation in ('pietoolchain-host (>= 0.3.7)', 'pietoolchain-sdk'):
        assert apt('apt-get', '-s', 'satisfy', relation, check=False).returncode != 0
    assert simulated(apt, 'install', 'pietoolchain-host=99', 'pietoolchain-sdk=99') == [
        ('cmake', '4.2'), ('pietoolchain-host', '99'), ('pietoolchain-sdk', '99')]


def test_failed_signature_stops_an_update_with_cached_lists(apt, tmp_path):
    release = tmp_path / 'pie/dists/resolute/InRelease'
    release.write_text(release.read_text().replace('Origin: Other', 'Origin: Changed'))
    result = apt('apt-get', 'update', '--error-on=any', check=False)
    assert result.returncode == 100 and 'signature' in result.stderr.lower()
