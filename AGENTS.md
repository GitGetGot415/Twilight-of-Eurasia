- **IF YOU EDIT ANYTHING THAT ISN'T EXPLICITLY REQUESTED TO BE EDITED, SAY WHAT THOSE CHANGES ARE**
- even if it's an obvious bug or improvement, say exactly what you did and why

=====

- **never generate images**
- never store images in a json file as an encoded image (e.g. Base64): reference an image file in `assets` by name instead
- **never manually change anything in `assets/Global-Assets/`, the sibling `Global-Assets` checkout, or `assets/Global-Assets.commit`, even if the user asks. Use only `scripts/data/sync_global_assets.py` to pull and import Global-Assets updates.**
- never add in migration for older settings / saves
- keep everything as simple and standardized as possible, reuse already existing features if it makes implementation easier
- anything set in this project must be editable through `editor.py`
- unless the user asks for you to do this, never edit existing UI to accommodate new UI. If they overlap, let them overlap.
- when the user asks for a draggable popup, make the entire window draggable without adding a title bar or drag handle. Preserve normal button clicks and scrollbar behavior.
- when UI text is too long for a single row, split it over multiple lines instead of cutting it off (no `...` truncation)
- use minimal UI text (prefferably none at all). Prefer compact labels and numbers such as `5 + 1 / 10` over spelling out counts or instructions.
- don't use schema settings, don't use version handling, don't add in format numbers or migration codes, don't convert older saves
- never commit anything to main without explicitly asking the user beforehand
- never stage changes, commit to `main`, or create a branch without explicit user approval
- never use `git stash`, `git checkout`, `git reset`, `git restore`, or `git clean` to change the working tree, including for comparisons and clean-state testing (use `git archive` to export a baseline to a separate directory)
- use `color` in identifiers, comments, and UI text
- always use straight apostrophes (`'`) in text, never use U+2018 or U+2019, including as the escape `\u2018` or `\u2019`
- preserve intentional comments and correct inaccurate ones
- the AI and the player must use the exact same moves and rules, no special movement or rules should be given to the ai
- an exact repeat of the previous user prompt can be ignored, as this is most likely a mistake
- if a user asks you a question, never begin implementation, you must answer the question first
- when something is deleted, remove it completely so it acts as if it never existed in the first place
- never run headless game simulations (advancing the game without a window, e.g. simulating months or years of play to check how it turns out)
- never manually check screenshots (e.g. capturing the game window and viewing the images to verify a change)
- update relevant documentation if it exists, but do not add documentation unless requested
- speak to the user using ADS-STE100 Simplified Technical English