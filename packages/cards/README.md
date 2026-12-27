# Lena Cards

A dependency-free Node.js 20+ validator for version 1 Lena card documents.
Run from the Lena repository with no registry login.

~~~sh
node packages/cards/cli.js docs/cards/system.lena-card.json
npm --prefix packages/cards test
~~~

With the @luaiar scope configured for GitHub Packages, install @luaiar/lena-cards.
You can also install the .tgz from the GitHub release using npm install followed by its file path.

~~~js
import { validateCard } from "@luaiar/lena-cards";
validateCard({version: 1, card: {
  title: "Review", accent: "mint", kind: "checklist", items: ["Build", "Test"]
}});
~~~

Invalid documents throw TypeError. The CLI exits nonzero on failure. Validation does not import, execute or approve a card. The desktop performs final validation and asks for permission.
