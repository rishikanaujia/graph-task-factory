"""What the API and the worker share about links sent by email (docs/product/R16.md).

The API records a request for a link; the worker decides what to send and
sends it. The names here are read by both, so that neither imports the other.
"""

from __future__ import annotations

# `on` or `off`, for the API and the worker alike. Off by default: no mail is sent.
EMAIL_LINKS_ENV = "GTF_EMAIL_LINKS"
# How long a link can be used, in minutes.
EMAIL_LINK_MINUTES_ENV = "GTF_EMAIL_LINK_MINUTES"

# What a link is for.
SIGN_UP, RESET = "sign_up", "reset"
# What the worker decided to send.
LINK, NOTICE, NOTHING = "link", "notice", "nothing"

# The page a link opens. The token follows a `#`, the part of an address a browser does not send.
LINK_PAGE = "/email-link"

# The most mails sent to one address in an hour, links and notes alike. A guess: enough for a person who
# asks again because the first was slow, too few for anyone to fill another person's inbox. A request
# past it is recorded and not sent; the API's answer is the same, so it says nothing about the address.
MAILS_PER_ADDRESS_PER_HOUR = 3
