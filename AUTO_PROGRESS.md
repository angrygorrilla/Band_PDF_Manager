# Progress: move a band to another person's Drive

Branch `auto/move-band`, from `auto/delete-band` (#46). This file goes in the last commit.

- Design: a band admin with their own Drive connected starts it. `band_move.py` copies old Drive -> new Drive
  (download with the old connection, upload with the new), tags copies with the move's id so a retry carries on, checks
  them all, and only then hands the records over.
- [ ] backend and tests
- [ ] Band tab and tests
- [ ] README, privacy page, TODO
