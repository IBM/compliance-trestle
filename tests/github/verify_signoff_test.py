# Copyright (c) 2026 The OSCAL Compass Authors. All rights reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Tests for GitHub Actions DCO verification script."""

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import urllib.error

import pytest

# Dynamically import verify_signoff module from .github/scripts/
script_path = pathlib.Path(__file__).resolve().parent.parent.parent / '.github' / 'scripts' / 'verify_signoff.py'
spec = importlib.util.spec_from_file_location('verify_signoff', script_path)
assert spec and spec.loader
verify_signoff = importlib.util.module_from_spec(spec)
sys.modules['verify_signoff'] = verify_signoff
spec.loader.exec_module(verify_signoff)


def _commit(name: str, email: str, signoffs: list, committer: tuple = None) -> dict:
    """Build commit data the way get_commit_info_from_git does."""
    cn, ce = committer or (name, email)
    return {
        'sha': 'a6d1237eb56549f04d39b7fef0a1ba6c27343bd8',
        'author_name': name,
        'author_email': email,
        'committer_name': cn,
        'committer_email': ce,
        'trailers': [f'{n} <{e}>' for n, e in signoffs],
        'parsed_trailers': [(n, e.lower()) for n, e in signoffs],
    }


def _verify(commits: list, login: str, uid: int, gh_user: dict) -> bool:
    return verify_signoff.verify_pr(
        base_sha='base', head_sha='head', pr_login=login, commits_data=commits, gh_user=gh_user
    )


ASISH = {'login': 'NopeCharon', 'id': 115794254, 'name': 'Asish', 'email': None}
ASISH_NR = '115794254+NopeCharon@users.noreply.github.com'
BAHAA = {'login': 'BahaaMattar', 'id': 165836773, 'name': 'Bahaa Mattar', 'email': None}
BAHAA_NR = '165836773+BahaaMattar@users.noreply.github.com'
CHAMP = {'login': 'Champbreed', 'id': 174110840, 'name': 'Simon Essien', 'email': 'simonessien01@gmail.com'}


def _squash(commits: list, login: str, gh_user: dict) -> list:
    all_signoffs = [t for c in commits for t in c['parsed_trailers']]
    return verify_signoff.verify_squash_compatibility(all_signoffs=all_signoffs, pr_login=login, gh_user=gh_user)


def test_asish_name_mismatch_case() -> None:
    """Historical failure (#2428 / #2392): commit author 'Asish', sign-off 'NopeCharon', no public email."""
    commits = [_commit('Asish', ASISH_NR, [('NopeCharon', ASISH_NR)])]
    _, commit_errors = verify_signoff.verify_individual_commits(commits)
    assert len(commit_errors) == 1
    assert _verify(commits, 'NopeCharon', 115794254, ASISH) is False


def test_bahaa_real_historical_commit() -> None:
    """Historical failure (#2415 / #2417), exact data: consistent gmail commit, but no public email."""
    commits = [_commit('Bahaa Mattar', 'bahaa.kmattar@gmail.com', [('Bahaa Mattar', 'bahaa.kmattar@gmail.com')])]
    _, commit_errors = verify_signoff.verify_individual_commits(commits)
    assert commit_errors == []
    errors = _squash(commits, 'BahaaMattar', BAHAA)
    assert len(errors) == 1
    assert 'public email is required' in errors[0]
    assert _verify(commits, 'BahaaMattar', 165836773, BAHAA) is False


def test_bahaa_email_mismatch_noreply_author() -> None:
    """Variation: noreply commit author with a gmail sign-off fails the per-commit check."""
    commits = [_commit('Bahaa Mattar', BAHAA_NR, [('Bahaa Mattar', 'bahaa.kmattar@gmail.com')])]
    _, commit_errors = verify_signoff.verify_individual_commits(commits)
    assert len(commit_errors) == 1


def test_public_email_and_matching_commits_pass() -> None:
    """Public email, commits authored and signed as profile name + public email: passes."""
    gh_user = {**BAHAA, 'email': 'bahaa.kmattar@gmail.com'}
    commits = [_commit('Bahaa Mattar', 'bahaa.kmattar@gmail.com', [('Bahaa Mattar', 'bahaa.kmattar@gmail.com')])]
    assert _verify(commits, 'BahaaMattar', 165836773, gh_user) is True


def test_commit_author_differs_from_public_email_fails_champbreed() -> None:
    """Champbreed: commits use champbreed1@gmail.com but the public email is simonessien01@gmail.com."""
    commits = [_commit('Simon Essien', 'champbreed1@gmail.com', [('Simon Essien', 'champbreed1@gmail.com')])]
    errors = _squash(commits, 'Champbreed', CHAMP)
    assert len(errors) == 1
    assert 'simonessien01@gmail.com' in errors[0]
    assert _verify(commits, 'Champbreed', 174110840, CHAMP) is False


def test_commit_author_name_differs_from_profile_name_fails() -> None:
    gh_user = {**ASISH, 'email': 'asish@example.com'}
    commits = [_commit('NopeCharon', 'asish@example.com', [('NopeCharon', 'asish@example.com')])]
    assert len(_squash(commits, 'NopeCharon', gh_user)) == 1


def test_signoff_for_profile_identity_required() -> None:
    """Author identity is right but the only sign-off matches a different committer identity."""
    gh_user = {**CHAMP}
    commits = [
        _commit(
            'Simon Essien',
            'simonessien01@gmail.com',
            [('Other Name', 'other@x.com')],
            committer=('Other Name', 'other@x.com'),
        )
    ]
    errors = _squash(commits, 'Champbreed', gh_user)
    assert len(errors) == 1
    assert 'No Signed-off-by' in errors[0]


def test_signoff_may_be_in_any_commit() -> None:
    """The squash message carries every commit's sign-off, so one commit with it is enough."""
    commits = [
        _commit('Simon Essien', 'simonessien01@gmail.com', [('Simon Essien', 'simonessien01@gmail.com')]),
        _commit('Simon Essien', 'simonessien01@gmail.com', [('Simon Essien', 'simonessien01@gmail.com')]),
    ]
    assert _squash(commits, 'Champbreed', CHAMP) == []


def test_no_public_email_fails() -> None:
    gh_user = {'login': 'alice', 'id': 1, 'name': 'Alice Smith', 'email': None}
    commits = [_commit('Alice Smith', 'a@x.com', [('Alice Smith', 'a@x.com')])]
    errors = _squash(commits, 'alice', gh_user)
    assert len(errors) == 1
    assert 'public email is required' in errors[0]


def test_org_member_follows_same_rules() -> None:
    """Org members/owners are not exempt: old identity 'degenaro' fails, profile identity passes (#2448)."""
    gh_user = {'login': 'degenaro', 'id': 520029, 'name': 'Lou DeGenaro', 'email': 'lou.degenaro@gmail.com'}
    old = [_commit('degenaro', 'lou.degenaro@gmail.com', [('degenaro', 'lou.degenaro@gmail.com')])]
    new = [_commit('Lou DeGenaro', 'lou.degenaro@gmail.com', [('Lou DeGenaro', 'lou.degenaro@gmail.com')])]
    assert _verify(old, 'degenaro', 520029, gh_user) is False
    assert _verify(new, 'degenaro', 520029, gh_user) is True


def test_profile_unavailable_fails_closed() -> None:
    assert len(_squash([], 'alice', None)) == 1


def test_login_used_when_profile_name_unset() -> None:
    gh_user = {'login': 'alice', 'id': 1, 'name': None, 'email': 'a@x.com'}
    commits = [_commit('alice', 'a@x.com', [('alice', 'a@x.com')])]
    assert _verify(commits, 'alice', 1, gh_user) is True


def test_case_insensitive_match_like_dco_bot() -> None:
    gh_user = {'login': 'alice', 'id': 1, 'name': 'Alice Smith', 'email': 'a@x.com'}
    commits = [_commit('Alice Smith', 'a@x.com', [('alice smith', 'A@X.com')])]
    assert _verify(commits, 'alice', 1, gh_user) is True


def test_signoff_matches_committer_identity() -> None:
    """DCO bot accepts a sign-off matching the committer name/email as well as the author's."""
    commits = [_commit('Alice Smith', 'alice@corp.com', [('Alice S', 'alice@home.com')], ('Alice S', 'alice@home.com'))]
    _, errors = verify_signoff.verify_individual_commits(commits)
    assert errors == []


def test_extract_signoffs_anywhere_in_message() -> None:
    msg = 'feat: x (#1)\n\n* one\n\nSigned-off-by: A B <a@b.com>\n\n* two\n\nsigned-off-by: C D <C@D.com>\n'
    assert verify_signoff.extract_signoffs(msg) == [('A B', 'a@b.com'), ('C D', 'c@d.com')]


def test_missing_signoff() -> None:
    _, commit_errors = verify_signoff.verify_individual_commits([_commit('Alice Smith', 'alice@example.com', [])])
    assert len(commit_errors) == 1
    assert 'missing a Signed-off-by trailer' in commit_errors[0]


def test_bot_author_skipped() -> None:
    assert verify_signoff.is_bot('dependabot[bot]') is True
    assert verify_signoff.is_bot('semantic-release') is True
    assert verify_signoff.is_bot('User Name', '49699333+dependabot[bot]@users.noreply.github.com') is True
    assert verify_signoff.is_bot('Alice Smith', 'alice@example.com') is False
    assert verify_signoff.verify_pr(base_sha='base', head_sha='head', pr_login='dependabot[bot]') is True


def test_every_failure_points_to_policy_doc(capsys) -> None:  # type: ignore[no-untyped-def]
    """Each failing path prints the policy URL, and the anchor it targets exists in CONTRIBUTING.md."""
    gh_ok = {'login': 'alice', 'id': 1, 'name': 'Alice Smith', 'email': 'a@x.com'}
    gh_noemail = {'login': 'alice', 'id': 1, 'name': 'Alice Smith', 'email': None}
    good = _commit('Alice Smith', 'a@x.com', [('Alice Smith', 'a@x.com')])
    scenarios = [
        ([_commit('Alice Smith', 'a@x.com', [])], gh_ok),  # missing sign-off
        ([_commit('Alice Smith', 'a@x.com', [('Other', 'o@x.com')])], gh_ok),  # sign-off mismatch
        ([good], None),  # profile unavailable
        ([good], gh_noemail),  # no public email
        ([_commit('A', 'b@x.com', [('A', 'b@x.com')])], gh_ok),  # commit identity differs from profile
        ([_commit('Alice Smith', 'a@x.com', [('Alice Smith', 'a@x.com')], ('x', 'y@x.com'))], gh_ok),  # passes
    ]
    for commits, gh_user in scenarios[:-1]:
        assert _verify(commits, 'alice', 1, gh_user) is False
        assert verify_signoff.POLICY_URL in capsys.readouterr().out
    assert _verify(scenarios[-1][0], 'alice', 1, scenarios[-1][1]) is True

    anchor = verify_signoff.POLICY_URL.split('#', 1)[1]
    contributing = (pathlib.Path(__file__).resolve().parent.parent.parent / 'CONTRIBUTING.md').read_text(
        encoding='utf-8'
    )
    headings = [
        ln.lstrip('#').strip().lower().replace('(', '').replace(')', '').replace(' ', '-')
        for ln in contributing.splitlines()
        if ln.startswith('#')
    ]
    assert anchor in headings


def _git(repo: pathlib.Path, *args: str, env: dict = None) -> str:  # type: ignore[assignment]
    full_env = {**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null', **(env or {})}
    return subprocess.run(
        ['git', *args], cwd=repo, env=full_env, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit_as(repo: pathlib.Path, name: str, email: str, message: str) -> str:
    env = {'GIT_AUTHOR_NAME': name, 'GIT_AUTHOR_EMAIL': email, 'GIT_COMMITTER_NAME': name, 'GIT_COMMITTER_EMAIL': email}
    _git(repo, '-c', 'commit.gpgsign=false', 'commit', '--allow-empty', '-m', message, env=env)
    return _git(repo, 'rev-parse', 'HEAD')


def test_real_git_parsing_and_pr_verification(tmp_path: pathlib.Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """End to end through git: real commits with multi-line messages, trailers anywhere, base..head range."""
    _git(tmp_path, 'init', '-q')
    base = _commit_as(tmp_path, 'Base', 'base@example.com', 'base')
    _commit_as(
        tmp_path,
        'Simon Essien',
        'simonessien01@gmail.com',
        'feat: x\n\nbody\n\nSigned-off-by: simon essien <SimonEssien01@gmail.com>\n',
    )
    head = _commit_as(tmp_path, 'Simon Essien', 'simonessien01@gmail.com', 'fix: y')
    monkeypatch.chdir(tmp_path)

    # Signed-off in one commit but the other has none: per-commit check fails
    assert verify_signoff.verify_pr(base, head, 'Champbreed', commits_data=None, gh_user=CHAMP) is False

    head = _commit_as(
        tmp_path,
        'Simon Essien',
        'simonessien01@gmail.com',
        'fix: z\n\nSigned-off-by: Simon Essien <simonessien01@gmail.com>',
    )
    sub = verify_signoff.get_commit_info_from_git(head)
    assert sub['parsed_trailers'] == [('Simon Essien', 'simonessien01@gmail.com')]
    assert sub['author_name'] == 'Simon Essien'
    assert sub['committer_email'] == 'simonessien01@gmail.com'


def test_real_git_asish_shape_fails(tmp_path: pathlib.Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _git(tmp_path, 'init', '-q')
    base = _commit_as(tmp_path, 'Base', 'base@example.com', 'base')
    head = _commit_as(tmp_path, 'Asish', ASISH_NR, f'fix\n\nSigned-off-by: NopeCharon <{ASISH_NR}>')
    monkeypatch.chdir(tmp_path)
    assert verify_signoff.verify_pr(base, head, 'NopeCharon', gh_user={**ASISH, 'email': 'asish@example.com'}) is False


def test_real_git_valid_pr_passes(tmp_path: pathlib.Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _git(tmp_path, 'init', '-q')
    base = _commit_as(tmp_path, 'Base', 'base@example.com', 'base')
    head = _commit_as(
        tmp_path,
        'Simon Essien',
        'simonessien01@gmail.com',
        'fix\n\nSigned-off-by: Simon Essien <simonessien01@gmail.com>',
    )
    monkeypatch.chdir(tmp_path)
    assert verify_signoff.verify_pr(base, head, 'Champbreed', gh_user=CHAMP) is True


def test_verify_pr_fails_closed_on_bad_range(tmp_path: pathlib.Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _git(tmp_path, 'init', '-q')
    monkeypatch.chdir(tmp_path)
    assert verify_signoff.verify_pr('', '', 'alice', gh_user=CHAMP) is False  # missing SHAs
    assert verify_signoff.verify_pr('deadbeef', 'cafebabe', 'alice', gh_user=CHAMP) is False  # unknown revisions


def test_get_gh_user_parses_response_and_fails_closed(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    class _Resp:
        def __enter__(self):  # type: ignore[no-untyped-def]
            return self

        def __exit__(self, *a):  # type: ignore[no-untyped-def]
            return False

        def read(self) -> bytes:
            return json.dumps({'login': 'alice', 'name': 'Alice', 'email': 'a@x.com'}).encode()

    monkeypatch.setattr(verify_signoff.urllib.request, 'urlopen', lambda *a, **k: _Resp())
    assert verify_signoff.get_gh_user('alice', 'tok')['email'] == 'a@x.com'
    assert verify_signoff.get_gh_user('dependabot[bot]') == {}

    def boom(*a, **k):  # type: ignore[no-untyped-def]
        raise urllib.error.HTTPError('u', 403, 'rate limit exceeded', None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(verify_signoff.urllib.request, 'urlopen', boom)
    assert verify_signoff.get_gh_user('alice') == {}
    # profile fetch failure must make the PR fail, not pass
    commits = [_commit('Alice', 'a@x.com', [('Alice', 'a@x.com')])]
    assert verify_signoff.verify_pr('b', 'h', 'alice', commits_data=commits) is False


def test_main_reads_event_payload_and_exits_nonzero(tmp_path: pathlib.Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    event = tmp_path / 'event.json'
    event.write_text(json.dumps({'pull_request': {'user': {'login': 'dependabot[bot]'}}}), encoding='utf-8')
    monkeypatch.setenv('GITHUB_EVENT_PATH', str(event))
    verify_signoff.main()  # bot PR: returns without exiting

    event.write_text(json.dumps({'pull_request': {'user': {'login': 'alice'}}}), encoding='utf-8')
    monkeypatch.delenv('BASE_SHA', raising=False)
    monkeypatch.delenv('HEAD_SHA', raising=False)
    with pytest.raises(SystemExit) as exc:
        verify_signoff.main()  # missing SHAs: fails closed
    assert exc.value.code == 1


def test_commits_from_other_authors_are_allowed() -> None:
    """A maintainer building on a contributor's branch (#2320/#2321) is fine: one profile sign-off is enough."""
    gh_user = {'login': 'degenaro', 'id': 1, 'name': 'Lou DeGenaro', 'email': 'lou.degenaro@gmail.com'}
    commits = [
        _commit(
            'Arpit Jain',
            '3242828+arpitjain099@users.noreply.github.com',
            [('Arpit Jain', '3242828+arpitjain099@users.noreply.github.com')],
        ),
        _commit('Lou DeGenaro', 'lou.degenaro@gmail.com', [('Lou DeGenaro', 'lou.degenaro@gmail.com')]),
    ]
    assert _verify(commits, 'degenaro', 1, gh_user) is True


def test_failure_messages_explain_why_and_the_policy(capsys) -> None:  # type: ignore[no-untyped-def]
    """Champbreed: sign-offs use champbreed1@gmail.com but the public email is simonessien01@gmail.com."""
    commits = [_commit('Simon Essien', 'champbreed1@gmail.com', [('Simon Essien', 'champbreed1@gmail.com')])]
    assert _verify(commits, 'Champbreed', 1, CHAMP) is False
    out = capsys.readouterr().out
    assert 'Why:' in out
    assert 'squash merged' in out
    assert 'Signed-off-by: Simon Essien <simonessien01@gmail.com>' in out
    assert verify_signoff.POLICY_URL in out


def test_profile_sign_off_comparison_is_case_insensitive_and_ignores_profile_whitespace() -> None:
    """Profile name ' Aman ' (as seen on GitHub) matches commits authored as 'Aman'."""
    gh_user = {'login': 'Aman-Cool', 'id': 1, 'name': 'Aman ', 'email': 'Aman017102007@gmail.com'}
    commits = [_commit('aman', 'aman017102007@gmail.com', [('Aman', 'aman017102007@gmail.com')])]
    assert _squash(commits, 'Aman-Cool', gh_user) == []
