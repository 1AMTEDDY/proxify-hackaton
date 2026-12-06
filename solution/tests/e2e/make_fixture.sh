#!/usr/bin/env bash
# Builds a small sample web project in $1 for end-to-end runs of the plugin.
set -euo pipefail
d="$1"; rm -rf "$d"; mkdir -p "$d"; cd "$d"
git init -q -b main; git config user.name "Sam Rivera"; git config user.email "sam@example.test"
mkdir -p src/checkout src/api scripts docs
cat > package.json <<'J'
{ "name": "shopfront", "version": "1.4.0", "scripts": { "test": "node scripts/test.js", "build": "node scripts/build.js" } }
J
echo "lockfileVersion: '9.0'" > pnpm-lock.yaml
cat > scripts/test.js <<'T'
const fs = require('fs');
if (!fs.existsSync('dist/app.js')) { console.error('Error: Cannot find module dist/app.js'); process.exit(1); }
console.log('tests ok');
T
cat > scripts/build.js <<'T'
const fs = require('fs'); fs.mkdirSync('dist', { recursive: true }); fs.writeFileSync('dist/app.js', '// built');
console.log('built');
T
echo "dist/" > .gitignore
echo "export function pay(){ return 'ok' }" > src/checkout/pay.js
echo "export function cart(){ return [] }" > src/checkout/cart.js
echo "export function getUser(){ return {} }" > src/api/users.js
cat > CLAUDE.md <<'M'
# Shopfront

Small demo store. Run tests with `npm run test:unit`. Config lives in `config/app.yml`.
Never run `npm install` here. We use pnpm.
M
git add -A; git commit -qm "initial shopfront"
git checkout -qb redesign; echo "/* new look */" > src/checkout/theme.css; git add -A; git commit -qm "redesign: new checkout look"; git checkout -q main
