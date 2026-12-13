# Word Replace (Chrome extension)

Replaces every occurrence of up to 8 words (or phrases) with other words on the web pages you
visit, keeping each matched word's case style and the page's own visual styling.
All words are configurable from the toolbar popup.

## Files
- manifest.json - Manifest V3 manifest (permission: storage; content script on all URLs)
- content.js - does the replacement in page text
- popup.html, popup.css, popup.js - settings popup (8 rows)
- icons/ - toolbar icons
- test/ - tests (not needed to run the extension)

## Install
1. Open chrome://extensions (in Brave: brave://extensions).
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked**.
4. Select the folder **chrome-word-replace** (this folder). If you loaded an older version, click the reload icon on its card instead.
5. Pin "Word Replace" from the puzzle-piece menu if you want it on the toolbar.

## Use
1. Click the Word Replace icon. The popup shows 8 rows: **Find**, **Replace with**, and a **Count**.
2. Fill in up to 8 Find / Replace-with pairs. Rows with a blank Find are skipped.
3. Options (apply to all rows):
   - **Case-sensitive** (off by default): only match the exact capitalization typed in Find.
   - **Whole word only** (on by default): "cat" matches "cat" but not "category".
   - **Keep same case style** (on by default): the replacement copies the matched word's case:
     CAT -> DOG, Cat -> Dog, cat -> dog. Mixed case such as cAt, or matches without letters,
     gets the replacement exactly as typed.
4. **Replace on this page** saves the settings, applies them to the open tab right away, and
   fills in each row's Count: the number of substitutions that row made on this page
   (skipped rows show a dash). The status line shows the total.
   The counts also fill in when the popup opens on a page.
5. **Save** stores the settings; open pages update immediately and settings sync with your Chrome profile.
6. If every Find is blank, the page's original text is restored.

## Notes
- All pairs are applied in a single pass over the original text, so one pair's replacement is
  never changed again by another pair. For example cat -> dog together with dog -> cat swaps the two words.
  If one Find is the start of another (e.g. "cat" and "cats"), the longer one wins.
- Counts are occurrences in the page text as it was before replacement, so they stay the same if you click again.
- Only text is changed (text node values); the page's HTML is never rewritten, so fonts, bold,
  links and colors stay the same.
- Script, style, form fields (input/textarea/select) and editable (contenteditable) areas are left alone.
  Nothing is sent anywhere.
- Text that arrives later (dynamic pages) is handled too.
- Settings from version 1.0 (a single Find / Replace pair) are moved into row 1 automatically.
- Pages you opened before installing the extension need a reload. Browser pages such as
  chrome:// pages can't be modified.

## Tests (on this Mac)
- node test/unit-test.js
- node test/browser-test.mjs   (loads the extension in Playwright's Chrome for Testing, headless)
