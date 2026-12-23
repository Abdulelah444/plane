# Invitations module

The Invitations module sends, tracks and expires the invitations Tenancy creates.

## Requests

| #   | Request                  | Who         | Refused when                    |
| --- | ------------------------ | ----------- | ------------------------------- |
| I1  | Send an invitation email | Invitations | the address is suppressed       |
| I2  | Remind an invitee        | Invitations | the invitation was already used |
| I3  | Expire stale invitations | Invitations | never                           |

An invitation can be resent at most three times. After the third reminder the invitee must be contacted by hand.
