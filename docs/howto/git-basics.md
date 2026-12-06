# Git basics (beginner)
**Words:** a *repo* is the project with its history. A *commit* is a saved snapshot. A *branch* is a parallel line of work. A *pull request (PR)* asks to merge a branch into `main`. *Push* sends commits to GitHub and *pull* gets them.

```bash
git clone git@github.com:stacey-barnett/meccanoid-brain-public.git   # first time
cd meccanoid-brain
git pull                        # get latest
git status                      # what changed
git add mac/sentry.py           # stage a file
git commit -m "sentry: shorter cooldown"   # snapshot with a message
git push                        # send to GitHub
```

**Branch + PR (for bigger changes):**
```bash
git switch -c aruco-v22         # new branch
# ...edit, add, commit...
git push -u origin aruco-v22
gh pr create --fill             # or open the PR on github.com
```
Review the diff on GitHub, merge, then run deploy.

**Tips:** write commit messages that say what changed and why. Pull before you start. Never commit `.env` files, keys, faces or logs (`.gitignore` helps). Undo a pushed commit with `git revert <hash>`, not by rewriting history. The Mac and my-windows-pc clones are read-only (deploy keys), so make edits from an account that can push.
