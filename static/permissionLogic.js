'use strict';

const MODELS_AREA = 'models.api';

function holdsAny(user, needs) {
  const held = new Set((user && user.permissions) || []);
  return needs.split(' ').some(need => held.has(need));
}

function permissionGroups(offered) {
  const groups = new Map();
  for (const permission of offered) {
    if (!groups.has(permission.group)) groups.set(permission.group, []);
    groups.get(permission.group).push(permission);
  }
  return [...groups].map(([name, permissions]) => ({ name, permissions }));
}

function areasForAccount(areas, isOwnAccount) {
  return isOwnAccount ? areas : areas.filter(area => area.name === MODELS_AREA);
}

function roleSummary(role, offered) {
  const accounts = `${role.accounts} ${role.accounts === 1 ? 'account' : 'accounts'}`;
  if (role.id === 'admin') return `everything · ${accounts}`;
  const labels = offered.filter(permission => role.permissions.includes(permission.name)).map(permission => permission.label);
  return `${labels.join(', ') || 'nothing'} · ${accounts}`;
}

function keyAreasText(key, areas) {
  const labels = new Map(areas.map(area => [area.name, area.label]));
  return key.scopes.map(name => labels.get(name) || name).join(', ') || 'no areas';
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { MODELS_AREA, holdsAny, permissionGroups, areasForAccount, roleSummary, keyAreasText };
}
