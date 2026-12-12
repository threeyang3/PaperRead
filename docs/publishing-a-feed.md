# Publishing a Feed

Set a stable feed ID, name, publisher attribution, separate data repository,
branch, and data licence. Then run:

```text
paperflow publish plan
paperflow publish build
paperflow publish validate
paperflow publish scan
paperflow publish diff <candidate>
```

After a successful manual publication, a data-source host may opt into
unattended publication from the Control Center. Automatic publication keeps the
same validation and privacy gates. The checked-out branch, origin and sole push
URL must match the configured destination. Before rebuilding, automation pauses
if it finds staged, modified, untracked or ignored files, including files under
managed directories. For automatic pushes, the local and remote branch tips
must also match. Review any unpublished commits in the separate Feed repository
before resuming, including a publication commit left by a failed push.
Unchanged builds produce no commits. Turn off the automation track
to revoke authorization.

Build is local. Review the separate data repository before any explicit Git
commit or push. PaperFlow does not store PATs in Workspace configuration.
