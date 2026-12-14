#!/bin/sh
# Copies the secret-scanning pre-commit hook into .git/hooks (git doesn't version hooks).
# A copy rather than core.hooksPath, so tools that manage hooksPath still run it.
printf '%s\n' '#!/bin/sh' \
  'gitleaks git --pre-commit --staged --redact -v || { echo "gitleaks found a secret. Commit blocked."; exit 1; }' \
  > .git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
echo "pre-commit hook installed"
