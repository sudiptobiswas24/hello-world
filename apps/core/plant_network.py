"""
Reached from outside the plant (the owner, 13 December 2026: many staff need it on their phones).

The server sits on the plant network, so the floor and the weighbridge keep working when the internet does not
(docs/PILOT.md). Given a public name (RUNBOOK.md, "Reached from outside the plant") it answers the internet as
well. settings.PLANT_NETWORKS (ERP_PLANT_NETWORKS: address ranges such as 192.168.1.0/24, comma-separated) says
which callers are the plant's, read from the address the proxy saw (auth.client_address). From anywhere else:

- the station pages and the admin are not served (PlantOnly): a station tablet signs in with a login every
  tablet shares and an operator's PIN, and the admin is the keeper's; neither is for the internet;
- an integration's API key is refused (api_keys.ApiKeyAuthentication): the scale bridges, and every integration
  so far, sit in the plant;
- every login needs its second factor, whatever its rights (second_factor.needs_code): elsewhere a password is
  all a guesser needs;
- a login with no factor yet cannot enrol one there (second_factor.step): whoever held only its password would
  enrol their own phone. A person enrols at the plant once, and that phone then signs in from anywhere.

The plant's server does not start without it (config/settings.py, O685): left empty, every caller counted as
the plant's, the internet's included. On a developer's machine it may be empty, and every caller is then the
plant's. With ranges given, a request whose address cannot be read is not the plant's; a request that is no
request (a command) is, and so is the machine itself (the container asking its own /healthz/).

A request the proxy marks as come through the public listener (X-ERP-Zone: public, RUNBOOK.md) is outside,
whatever its address: a router that rewrites callers' addresses to its own made the internet "the plant", and
only a phone on mobile data showed it. A caller can mark itself public and only lose by it; it cannot mark itself
the plant's, since the plant is said by address alone.
"""

import ipaddress

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponseForbidden

# Served only to the plant network, by path.
PLANT_ONLY = ("/station/", "/admin/", "/healthz/")
OUTSIDE = ("{what} answers only on the plant network. From outside the plant, sign in to the office application "
           "with your second factor.")

_parsed = {}


def networks():
    """settings.PLANT_NETWORKS as address ranges; a range that is not one stops the server, said in words."""
    given = tuple(getattr(settings, "PLANT_NETWORKS", ()) or ())
    if given not in _parsed:
        ranges = []
        for text in given:
            try:
                ranges.append(ipaddress.ip_network(str(text).strip(), strict=False))
            except ValueError:
                raise ImproperlyConfigured(
                    f"ERP_PLANT_NETWORKS: {text!r} is not an address range, such as 192.168.1.0/24.") from None
        _parsed[given] = ranges
    return _parsed[given]


def from_the_plant(request):
    """Whether `request` came from the plant network: never through the public listener; always with no request,
    from the machine itself, or while no network is named (a developer's machine only: the plant's server
    refuses to start so)."""
    if request is not None and (getattr(request, "META", {}) or {}).get("HTTP_X_ERP_ZONE", "").strip().lower() == "public":
        return False
    ranges = networks()
    if not ranges or request is None:
        return True
    from .auth import client_address

    address = client_address(request)
    try:
        caller = ipaddress.ip_address(address or "")
    except ValueError:
        return False
    if caller.version == 6 and caller.ipv4_mapped:
        caller = caller.ipv4_mapped
    return caller.is_loopback or any(caller in network for network in ranges)


class PlantOnly:
    """Middleware: the station pages and the admin, refused to a caller outside the plant network."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(PLANT_ONLY) and not from_the_plant(request):
            what = ("The station" if request.path.startswith("/station/")
                    else "The health check" if request.path.startswith("/healthz/") else "The admin")
            return HttpResponseForbidden(OUTSIDE.format(what=what), content_type="text/plain; charset=utf-8")
        return self.get_response(request)
