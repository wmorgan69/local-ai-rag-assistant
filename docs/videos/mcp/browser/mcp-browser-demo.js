/* global callMcpTool */
'use strict';

const question = document.querySelector('#question');
const discoverButton = document.querySelector('#discover');
const searchButton = document.querySelector('#search');
const searchStatus = document.querySelector('#search-status');
let repository;

function showError(error) {
  const alert = document.querySelector('#error');
  alert.textContent = `MCP request failed: ${error.message}`;
  alert.hidden = false;
}

async function discover() {
  discoverButton.disabled = true;
  document.querySelector('#error').hidden = true;
  document.querySelector('#repository-status').textContent = 'Calling list_repositories through the real MCP client…';
  try {
    const output = await callMcpTool('list_repositories', {});
    repository = output.repositories[0];
    document.querySelector('#repository-output').textContent = JSON.stringify(output, null, 2);
    document.querySelector('#repository-status').textContent = `${repository.label} — ${repository.index_status} index`;
    document.querySelector('#repositories').hidden = false;
    document.querySelector('#repositories').open = true;
    question.disabled = false;
    searchButton.disabled = false;
    searchStatus.textContent = 'Ready. Type the exact demo question to call search_repositories.';
  } catch (error) {
    document.querySelector('#repository-status').textContent = 'Repository discovery failed.';
    discoverButton.disabled = false;
    showError(error);
  }
}

discoverButton.addEventListener('click', discover);

document.querySelector('form').addEventListener('submit', async event => {
  event.preventDefault();
  searchButton.disabled = true;
  document.querySelector('#error').hidden = true;
  document.querySelector('#results').hidden = true;
  document.querySelector('#next-step').hidden = true;
  document.querySelector('#sources').replaceChildren();
  const input = { query: question.value, repository_id: repository.repository_id, method: 'semantic' };
  document.querySelector('#search-input').textContent = JSON.stringify(input, null, 2);
  document.querySelector('#search-call').hidden = false;
  searchStatus.textContent = 'Calling search_repositories through the real MCP client…';
  try {
    const output = await callMcpTool('search_repositories', input);
    for (const source of output.sources) {
      const details = document.createElement('details');
      details.dataset.path = source.path;
      const summary = document.createElement('summary');
      summary.textContent = `${source.path}:${source.start_line}–${source.end_line}`;
      const label = document.createElement('p');
      label.className = 'source-label';
      label.textContent = `${source.repository_label} | Retrieved excerpt; boundary lines may be partial.`;
      const excerpt = document.createElement('pre');
      excerpt.textContent = source.excerpt;
      details.append(summary, label, excerpt);
      document.querySelector('#sources').append(details);
    }
    document.querySelector('#result-count').textContent = `${output.sources.length} real source excerpts returned (${output.method}).`;
    document.querySelector('#results').hidden = false;
    document.querySelector('#next-step').hidden = false;
    searchStatus.textContent = 'Search complete. Expand a source to inspect its excerpt and citation.';
  } catch (error) {
    searchStatus.textContent = 'Search failed. No success result is available.';
    showError(error);
  } finally {
    searchButton.disabled = false;
  }
});
