# Tenancy module

The Tenancy module owns who belongs to which workspace and what they may do.

## What it is

The Tenancy module owns who belongs to which workspace and what they may do. Customer admins use it to invite people and change their roles; everyone else touches it only through the screens that ask who you are.

It is the only module that knows the difference between an invitation that has been sent and a person who has actually joined.

## Requests

| #   | Request                | Who                | Refused when                                                              |
| --- | ---------------------- | ------------------ | ------------------------------------------------------------------------- |
| R1  | Create an invitation   | A workspace admin  | the email is already a member; the address is not a valid email           |
| R2  | List invitations       | A workspace admin  | the caller is not an admin                                                |
| R3  | Change a member's role | A workspace admin  | this would leave the workspace with no admin; the role is not one we know |
| R4  | Remove a member        | A workspace admin  | the member still owns a project                                           |
| R5  | Accept an invitation   | The invited person | the invitation has expired; the invitation was already used               |

## Invite people

Invitations expire after seven days. We do not retry sending an invitation email automatically.

OPEN: Should an admin be able to extend an invitation's expiry?

## Your key

```ts
export function canInvite(member: Member, invites: Invitation[]): boolean {
  return invites.some((invite) => invite.email === member.email);
}
```

## Tests

| case                                              | expectation                   |
| ------------------------------------------------- | ----------------------------- |
| an admin invites a new address                    | the invitation is created     |
| a non-admin invites                               | refused with 403              |
| an invitation is accepted twice                   | the second attempt is refused |
| an expired invitation is accepted                 | refused                       |
| a member learns when someone leaves the workspace | the member is told            |
