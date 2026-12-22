'use strict';

function documentsUrl(projectId) {
  return projectId ? `/api/projects/${encodeURIComponent(projectId)}/documents` : '/api/documents';
}

function chatsByProject(sessions, projects) {
  const inProject = new Map(projects.map(project => [project.id, []]));
  const rest = [];
  for (const session of sessions) {
    const chats = inProject.get(session.project_id);
    if (chats) chats.push(session);
    else rest.push(session);
  }
  return { inProject, rest };
}

function projectMoveTargets(projects, session) {
  const targets = projects
    .filter(project => project.id !== session.project_id)
    .map(project => ({ label: '→ ' + project.name, projectId: project.id }));
  if (session.project_id) targets.push({ label: '→ (no project)', projectId: '' });
  return targets;
}

function projectDeleteUrl(projectId, chats) {
  return `/api/projects/${encodeURIComponent(projectId)}?chats=${chats}`;
}

function projectBannerText(project, projectId, projectsLoaded) {
  if (project) return `Project "${project.name}": what this chat remembers, and PDFs attached here, stay in the project.`;
  if (!projectId || !projectsLoaded) return '';
  return "This chat's project can't be found, so it can't be answered. Its menu in the sidebar can move it out of the project.";
}

function emptyProjectListText(listWasDamaged) {
  return listWasDamaged
    ? 'Your project list could not be read. The damaged file was kept: ask an admin to put it back.'
    : 'No projects yet';
}

if (typeof module !== 'undefined') {
  module.exports = { documentsUrl, chatsByProject, projectMoveTargets, projectDeleteUrl, projectBannerText, emptyProjectListText };
}
