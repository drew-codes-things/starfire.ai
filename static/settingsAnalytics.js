'use strict';

const analyticsEls = {
  days: $('analyticsDays'), totals: $('analyticsTotals'), problem: $('analyticsProblem'),
  models: $('analyticsModels'), byDay: $('analyticsByDay'),
};
const ANALYTICS_FIGURES = ['replies', 'input_tokens', 'output_tokens', 'errors'];
let newestAnalyticsRequest = 0;

function analyticsCell(tag, text) {
  const cell = document.createElement(tag);
  cell.textContent = text;
  return cell;
}

function analyticsRow(name, figures) {
  const row = document.createElement('tr');
  const heading = analyticsCell('th', name);
  heading.setAttribute('scope', 'row');
  row.append(heading, ...ANALYTICS_FIGURES.map(figure => analyticsCell('td', figures[figure].toLocaleString())));
  return row;
}

function analyticsTotalsText(totals) {
  return `${totals.replies.toLocaleString()} replies · ${totals.input_tokens.toLocaleString()} tokens in · ` +
    `${totals.output_tokens.toLocaleString()} tokens out · ${totals.errors.toLocaleString()} errors`;
}

function unreadableAccountsText(count) {
  return count ? `The usage file of ${count} ${count === 1 ? 'account' : 'accounts'} could not be read, so these figures are too low.` : '';
}

function showAnalytics(report) {
  analyticsEls.totals.textContent = analyticsTotalsText(report.totals);
  analyticsEls.problem.textContent = unreadableAccountsText(report.unreadable_accounts);
  analyticsEls.models.replaceChildren(...report.by_model.map(figures => analyticsRow(figures.model, figures)));
  analyticsEls.byDay.replaceChildren(...report.by_day.map(figures => analyticsRow(figures.day, figures)));
}

async function refreshAnalytics() {
  if (!holdsAny(currentUser, 'analytics.read')) return;
  const request = ++newestAnalyticsRequest;
  try {
    const report = await accountRequest('GET', `/api/analytics?days=${encodeURIComponent(analyticsEls.days.value)}`);
    if (request === newestAnalyticsRequest) showAnalytics(report);
  } catch (e) {
    if (request === newestAnalyticsRequest) analyticsEls.problem.textContent = e.message;
  }
}

analyticsEls.days.onchange = refreshAnalytics;
