// Every released version, newest first. Add a line at the top with each release (tests/test_docs.py checks the
// first one matches wikiai/__init__.py). Each is a git tag "v" + version; its zip holds both installers.
const VERSIONS = [
  { v: '2.8.1', date: '2026-11-29', notes: 'Checks answers against the articles and marks what it couldn\'t find. Fewer made-up facts.' },
  { v: '2.8.0', date: '2026-11-28', notes: 'Better searching, Qwen 3.5 4B for 8 GB computers, stops answers that repeat forever, installer fixes.' },
  { v: '2.7.0', date: '2026-11-20', notes: 'Reads the parts of an article that match the question, shows the passage behind each link, suggests Qwen 3.5 9B.' },
  { v: '2.6.0', date: '2026-11-20', notes: 'One-step installer, safer Wikipedia downloads from several mirrors, a choice of models.' },
  { v: '2.5.1', date: '2026-11-17', notes: 'The first version in the repository.' },
];

const REPO = 'Andqiu1/wiki-ai';

function zipUrl(v) {
  return 'https://github.com/' + REPO + '/archive/refs/tags/v' + v + '.zip';
}

function formatDate(iso) {
  return new Date(iso + 'T12:00:00').toLocaleDateString('en-US', { year: 'numeric', month: 'long', day: 'numeric' });
}

// Versions tagged after this page was last published: asks GitHub, and calls back with the full list (newest first).
// Without internet access to GitHub, the list above is used as it is.
function withNewerVersions(callback) {
  callback(VERSIONS);
  fetch('https://api.github.com/repos/' + REPO + '/tags?per_page=100')
    .then(r => r.ok ? r.json() : Promise.reject(r.status))
    .then(tags => {
      const parse = s => (s.match(/^(\d+)\.(\d+)\.(\d+)$/) || []).slice(1).map(Number);
      const known = new Set(VERSIONS.map(x => x.v));
      const extra = tags.map(t => t.name.replace(/^v/, '')).filter(v => parse(v).length && !known.has(v))
        .map(v => ({ v, date: '', notes: '' }));
      if (!extra.length) return;
      const all = VERSIONS.concat(extra).sort((a, b) => {
        const x = parse(a.v), y = parse(b.v);
        return y[0] - x[0] || y[1] - x[1] || y[2] - x[2];
      });
      callback(all);
    })
    .catch(() => {});
}
