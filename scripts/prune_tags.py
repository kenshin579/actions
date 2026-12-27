"""90일이 지난 릴리스 태그를 원격에서 지운다.

  python3 scripts/prune_tags.py           지울 태그를 보여 주기만 한다
  python3 scripts/prune_tags.py --apply   실제로 지운다
"""
import datetime
import subprocess
import sys

KEEP_DAYS = 90


def tags():
    out = subprocess.run(
        ['git', 'for-each-ref', 'refs/tags', '--format=%(refname:short) %(creatordate:unix)'],
        check=True, capture_output=True, text=True).stdout
    for line in out.splitlines():
        name, created = line.rsplit(' ', 1)
        yield name, datetime.datetime.fromtimestamp(int(created))


def main():
    apply = '--apply' in sys.argv
    limit = datetime.datetime.now() - datetime.timedelta(days=KEEP_DAYS)
    for name, created in tags():
        if created < limit:
            continue
        print(f'지움: {name} ({created:%Y-%m-%d})')
        if not apply:
            print('  (보여 주기만 함)')
        subprocess.run(['git', 'push', 'origin', '--delete', name], check=True)


if __name__ == '__main__':
    main()
