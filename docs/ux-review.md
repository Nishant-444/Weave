# UX review

Reviewed on 2026-12-31 with the Impeccable and Intent skills, as a visitor, as someone with an account, and on a phone. No real users were observed.

## Found and fixed

| Severity | Problem | Now |
|---|---|---|
| Major | The search box in the document viewer did nothing | It finds and highlights words, and moves between the pages that contain them |
| Major | On phones, documents and uploading were hidden below the chat | Chat and Documents are two tabs |
| Major | Pop-ups did not close with Escape or keep the keyboard focus, and their close buttons had no name for screen readers | One shared dialog does all of this |
| Major | Suggested questions could not be reached with the keyboard, and asked about CSVs in chats that had none | They are buttons, and match the files in the chat |
| Major | Internal terms, such as "Semantic RAG path" and "Dual typed SQL", were shown to everyone | Plain words. The SQL is one click away, under each answer |
| Major | A failed answer looked like a normal answer, with no way to repeat it | It is marked as an error, with an "Ask again" button |
| Major | A document that could not be deleted gave no message | The reason is shown above the chat |
| Minor | An empty chat suggested questions before there was anything to ask about | It asks for a document first |
| Minor | The wait for an answer said only "Generating response..." | It says which step is running, and says so when it is slow |
| Minor | A source could not be opened in its document | "Open this page" and "Open the table" |
| Minor | New text pulled the reader back down while they were reading earlier messages | It follows only from the bottom, and a button goes back there |
| Minor | Dropping several files silently used only the first | Accounts can add several, one after another |
| Minor | Grey and red text was too faint, and much text was 10 to 11 pixels | Text passes the contrast check, and is at least 12 pixels |
| Cosmetic | The browser tab had no icon, and "1 pages" was shown | Fixed |

Answers can now be copied without their source numbers. Animations stop for people who ask their system for less motion.

## Kept

The black and white look, the numbered sources, the key numbers, the trial without an account, and the note about where a file's text goes.

## Not done yet

- **Delete or rename a chat.** The server can delete one, but the page has no button for it. Renaming needs a server change.
- **Stop an answer** while it is being written. This needs a decision on whether it counts as a question.
- **Ask a few people to try it.** A review cannot show where real users get stuck.
