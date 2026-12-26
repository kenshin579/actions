#!/usr/bin/env bash
# actionlint 를 받아 체크섬을 확인하고 PATH 에 더한다. GitHub 의 Linux x64 러너에서 쓴다.
#   install_actionlint.sh 1.7.12
set -euo pipefail

version="$1"
dir="$RUNNER_TEMP/actionlint"
file="actionlint_${version}_linux_amd64.tar.gz"
sums="actionlint_${version}_checksums.txt"
url="https://github.com/rhysd/actionlint/releases/download/v${version}"

mkdir -p "$dir"
cd "$dir"
curl -fsSL --retry 3 -O "$url/$file" -O "$url/$sums"
grep -F "  $file" "$sums" | sha256sum -c -
tar xzf "$file" actionlint
echo "$dir" >> "$GITHUB_PATH"
./actionlint -version
