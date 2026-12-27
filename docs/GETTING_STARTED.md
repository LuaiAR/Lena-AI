# First contribution walkthrough

Try a small card change without installing any model weights. Read the [sample card](cards/system.lena-card.json), then follow the code from the Python validator in backend/skills/cards.py to the desktop card in frontend/src/components/core/Deck.tsx. Android reads shared card state through backend/mobile/routes.py.

To test a new display field, start with a failing test in backend/tests/test_dynamic_cards.py. Include missing and invalid inputs. Use synthetic labels, never stored user data. Update the validator and both displays, then run the targeted tests and frontend build.

~~~powershell
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_dynamic_cards.py backend/tests/test_core_navigation.py -q
npm.cmd --prefix frontend run build
~~~

Run the Android build when changing mobile code. A display card must never execute downloaded code or grant device permissions. Include the exact checks you ran and any untested platforms in the pull request.
