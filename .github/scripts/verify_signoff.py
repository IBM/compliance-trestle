#!/usr/bin/env python3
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
"""Verify DCO sign-offs on a pull request so that squash and merge is very unlikely to cause a DCO failure.

Run by .github/workflows/verify-signoff.yml on every pull request into develop. Two phases:

1. Each non-merge commit must carry a Signed-off-by whose name and email match its author or committer
   (the same case-insensitive rule the DCO bot applies).
2. GitHub authors the squash commit with the PR author's profile name and an email taken from private account
   settings that the API does not expose, and the DCO bot needs a Signed-off-by matching that author. The outcome
   is made predictable by requiring a public profile email (which GitHub uses for the squash commit in practice)
   and a Signed-off-by for "<profile name> <public email>" in the PR's commit messages. This gives high, not
   absolute, confidence: the API cannot confirm which email GitHub will use.

Bot authors are skipped; every other author, organization members included, must satisfy the rules.
Every failure prints a GitHub ::error:: annotation with the reason, the fix and POLICY_URL.
Environment: GITHUB_EVENT_PATH (event payload), BASE_SHA/HEAD_SHA (fallbacks), GITHUB_TOKEN (profile lookup).
"""

import json
import os
import re
import subprocess
import sys
import urllib.request
from typing import Any, Dict, List, Optional, Set, Tuple

# Same pattern the DCO bot (probot/dco) uses; applied to the whole commit message, not just trailers.
SIGNOFF_RE = re.compile(r'^Signed-off-by: (.*) <(.*)>\s*$', re.IGNORECASE | re.MULTILINE)

# Policy documentation linked from every failure message.
POLICY_URL = (
    'https://github.com/oscal-compass/compliance-trestle/blob/develop/CONTRIBUTING.md'
    '#dco-requirements-for-pull-requests-squash-and-merge'
)


def extract_signoffs(message: str) -> List[Tuple[str, str]]:
    """Return all (name, lowercase_email) Signed-off-by entries found anywhere in a commit message."""
    return [(m.group(1).strip(), m.group(2).strip().lower()) for m in SIGNOFF_RE.finditer(message or '')]


def signoff_matches(signoff: Tuple[str, str], names: Set[str], emails: Set[str]) -> bool:
    """DCO bot rule: name matches one of the names and email matches one of the emails (case-insensitive)."""
    return signoff[0].lower() in {n.lower() for n in names} and signoff[1].lower() in {e.lower() for e in emails}


def is_bot(name: Optional[str], email: Optional[str] = None) -> bool:
    """Check if an author name or email belongs to an automated bot."""
    patterns = r'\[bot\]|semantic-release|dependabot'
    return bool((name and re.search(patterns, name, re.I)) or (email and re.search(patterns, email, re.I)))


def get_gh_user(login: str, token: Optional[str] = None) -> Dict[str, Any]:
    """Fetch the public GitHub profile (name, email, ...) for a login; return {} if it cannot be read."""
    if not login or is_bot(login):
        return {}
    url = f'https://api.github.com/users/{login}'
    req = urllib.request.Request(url)  # noqa: S310
    if token:
        req.add_header('Authorization', f'token {token}')
    req.add_header('User-Agent', 'verify-signoff-action')
    try:
        with urllib.request.urlopen(req, timeout=10) as response:  # noqa: S310
            return json.loads(response.read().decode('utf-8'))
    except Exception as e:
        print(f'::warning::Could not query GitHub user profile for {login}: {e}')
        return {}


def get_commit_info_from_git(commit_sha: str) -> Dict[str, Any]:
    """Retrieve author, committer and Signed-off-by lines (anywhere in the message) for a commit via Git CLI."""
    out = subprocess.check_output(
        ['git', 'log', '-1', '--format=%an%x00%ae%x00%cn%x00%ce%x00%B', commit_sha], text=True
    )
    an, ae, cn, ce, message = out.split('\x00', 4)
    parsed_trailers = extract_signoffs(message)

    return {
        'sha': commit_sha,
        'author_name': an,
        'author_email': ae,
        'committer_name': cn,
        'committer_email': ce,
        'trailers': [f'{n} <{e}>' for n, e in parsed_trailers],
        'parsed_trailers': parsed_trailers,
    }


def verify_individual_commits(commits_data: List[Dict[str, Any]]) -> Tuple[List[Tuple[str, str]], List[str]]:
    """Phase 1: verify each commit has a Signed-off-by matching its author or committer (bots skipped).

    Returns every Signed-off-by found (for phase 2) and the list of error messages.
    """
    all_signoffs: List[Tuple[str, str]] = []
    errors: List[str] = []

    print('========================================')
    print('  Individual Commit Verification')
    print('========================================')

    for c in commits_data:
        sha = c.get('sha', '')[:8]
        an = c.get('author_name', '')
        ae = c.get('author_email', '')
        parsed_trailers = c.get('parsed_trailers', [])
        trailer_lines = c.get('trailers', [])

        all_signoffs.extend(parsed_trailers)

        print(f'Commit:      {sha}')
        print(f'Author:      {an} <{ae}>')
        print(f'Signed-off:  {trailer_lines if trailer_lines else "<none>"}')

        if is_bot(an, ae):
            print('⏭  SKIP: bot author\n')
            continue

        if not parsed_trailers:
            msg = f'Commit {sha} is missing a Signed-off-by trailer.'
            print(f'::error::{msg}')
            print('::error::Fix: amend the commit with: git commit --amend -s')
            print(f'::error::Policy: {POLICY_URL}\n')
            errors.append(msg)
            continue

        names = {an, c.get('committer_name', an)}
        emails = {ae, c.get('committer_email', ae)}
        author_signed = any(signoff_matches(t, names, emails) for t in parsed_trailers)
        if not author_signed:
            msg = f'Commit {sha} is not correctly signed off by its author ({an} <{ae}>).'
            print(f'::error::{msg}')
            print(f'::error::Commit Author: "{an} <{ae}>"')
            print(f'::error::Expected:      "Signed-off-by: {an} <{ae}>" (name/email compared case-insensitively)')
            print(f'::error::Found:         {trailer_lines}')
            print('::error::Fix: amend the commit so that Signed-off-by name and email match git author exactly.')
            print(f'::error::Policy: {POLICY_URL}\n')
            errors.append(msg)
        else:
            print('✅ PASS\n')

    return all_signoffs, errors


def verify_squash_compatibility(
    all_signoffs: List[Tuple[str, str]], pr_login: str, gh_user: Optional[Dict[str, Any]] = None
) -> List[str]:
    """Phase 2: require what squash and merge needs so the DCO bot can match the squash commit.

    GitHub authors the squash commit with the PR author's profile name (login if unset) and an email chosen from
    private account settings that the API does not expose; the squash message carries the Signed-off-by lines of
    the PR's commit messages (not the PR description). A public profile email is used by GitHub for the squash
    commit in practice, so for every PR author (organization members included) this requires:

      1. the GitHub profile is readable and has a public email, and
      2. a Signed-off-by for "<profile name> <public email>" exists in the PR's commit messages.

    Returns the error messages; each failure explains why it was flagged, how to fix it and links the policy.
    """
    errors: List[str] = []

    if is_bot(pr_login):
        return errors

    print('========================================')
    print('  Squash & Merge DCO Requirements')
    print('========================================')

    if not gh_user:
        msg = (
            f'Could not read the GitHub profile of {pr_login}, so squash and merge DCO requirements cannot be verified.'
        )
        print(f'::error::{msg}')
        print('::error::Fix: re-run this check; if it keeps failing the GitHub API may be unavailable.')
        print(f'::error::Policy: {POLICY_URL}\n')
        errors.append(msg)
        return errors

    name = (gh_user.get('name') or '').strip() or pr_login
    email = (gh_user.get('email') or '').strip().lower()

    if not email:
        msg = f'{pr_login} has no public email on their GitHub profile; a public email is required.'
        print(f'::error::{msg}')
        print(
            '::error::Why: this PR is squash merged. GitHub authors the squash commit with your profile name and an '
            'email from private account settings, and the DCO check after merge needs a Signed-off-by matching it. '
            'A public email is how this check knows which email will be used.'
        )
        print(
            '::error::Fix: set a Public email at https://github.com/settings/profile, then add a commit with '
            f'"Signed-off-by: {name} <that email>" (git config user.name/user.email, then git commit --amend -s --reset-author).'
        )
        print(f'::error::Policy: {POLICY_URL}\n')
        errors.append(msg)
        return errors

    if not any(signoff_matches(t, {name}, {email}) for t in all_signoffs):
        msg = f'No Signed-off-by for "{name} <{email}>" found in the PR commits.'
        print(f'::error::{msg}')
        print(
            f'::error::Why: this PR is squash merged. GitHub will author the squash commit as "{name}" with your '
            'account email, and the DCO check after merge needs a Signed-off-by matching your GitHub profile name and '
            f'public email ({email}).'
        )
        print(f'::error::Found sign-off trailer(s): {[f"{n} <{e}>" for n, e in all_signoffs]}')
        print(
            f'::error::Fix: add "Signed-off-by: {name} <{email}>" to a commit message (set git user.name/user.email '
            'to your profile name and public email, then git commit --amend -s --reset-author). '
            'If your sign-offs use another email, either use your public email or change your public email to match.'
        )
        print('::error::A sign-off in the PR description is not carried into the squash commit and does not count.')
        print(f'::error::Policy: {POLICY_URL}\n')
        errors.append(msg)
        return errors

    print(f'✅ Squash & Merge DCO requirements met: sign-off found for "{name} <{email}>".\n')
    return errors


def verify_pr(
    base_sha: str,
    head_sha: str,
    pr_login: str,
    gh_token: Optional[str] = None,
    commits_data: Optional[List[Dict[str, Any]]] = None,
    gh_user: Optional[Dict[str, Any]] = None,
) -> bool:
    """Run both phases for a PR and return True if it may be squash merged.

    commits_data and gh_user are looked up (git log base..head, GitHub API) when not supplied; tests pass them in.
    """
    if is_bot(pr_login):
        print(f'⏭  SKIP: bot PR author ({pr_login})')
        return True

    if commits_data is None:
        if not base_sha or not head_sha:
            print('::error::Missing BASE_SHA or HEAD_SHA.')
            return False

        try:
            commits_out = subprocess.check_output(
                ['git', 'log', '--no-merges', '--format=%H', f'{base_sha}..{head_sha}'], text=True
            ).strip()
        except subprocess.CalledProcessError as e:
            print(f'::error::Failed to list commits between {base_sha} and {head_sha}: {e}')
            return False

        commit_shas = [c.strip() for c in commits_out.splitlines() if c.strip()]
        if not commit_shas:
            print('No commits found to verify.')
            return True

        commits_data = [get_commit_info_from_git(c) for c in commit_shas]

    all_signoffs, commit_errors = verify_individual_commits(commits_data)

    if gh_user is None and pr_login:
        gh_user = get_gh_user(pr_login, gh_token)

    squash_errors = verify_squash_compatibility(all_signoffs=all_signoffs, pr_login=pr_login, gh_user=gh_user)

    print('========================================')
    all_errors = commit_errors + squash_errors
    if all_errors:
        print(f'::error::{len(all_errors)} DCO sign-off check(s) failed. See the policy: {POLICY_URL}')
        return False

    print('All commits and squash merge verification passed DCO sign-off check.')
    return True


def main() -> None:
    """Entry point for the GitHub Actions workflow: read the PR event, verify, exit 1 on failure."""
    event_path = os.environ.get('GITHUB_EVENT_PATH')
    event_data = {}
    if event_path and os.path.exists(event_path):
        with open(event_path, 'r', encoding='utf-8') as f:
            event_data = json.load(f)

    pr_data = event_data.get('pull_request', {})
    pr_user = pr_data.get('user', {})
    pr_login = pr_user.get('login', '')
    base_sha = pr_data.get('base', {}).get('sha') or os.environ.get('BASE_SHA', '')
    head_sha = pr_data.get('head', {}).get('sha') or os.environ.get('HEAD_SHA', '')
    gh_token = os.environ.get('GITHUB_TOKEN', '')

    success = verify_pr(base_sha=base_sha, head_sha=head_sha, pr_login=pr_login, gh_token=gh_token)

    if not success:
        sys.exit(1)


if __name__ == '__main__':
    main()
