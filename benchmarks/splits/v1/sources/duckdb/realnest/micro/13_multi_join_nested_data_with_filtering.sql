SELECT gh_pull.pull_request.base.repo.language AS language,
    gh_issue.issue.user.login AS login,
    gh_pull.pull_request.title AS title,
    gh_pull.pull_request.html_url AS url
FROM gh_issue, gh_pull 
WHERE gh_pull.pull_request.base.repo.owner = gh_issue.issue.user
    AND gh_pull.pull_request.user = gh_pull.pull_request.base.repo.owner
    AND gh_issue.issue.assignee = gh_pull.pull_request.base.repo.owner
    AND gh_pull.pull_request.assignee = gh_pull.pull_request.base.repo.owner
    AND gh_pull.pull_request.merged = 'true'
    AND gh_pull.pull_request.state = 'closed'
ORDER BY language, title;
