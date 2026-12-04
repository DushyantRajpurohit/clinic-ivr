"""Create or update the LiveKit SIP trunks and dispatch rule from trunks.json."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

from livekit import api

logger = logging.getLogger("clinic-ivr.bootstrap")

TRUNKS_PATH = os.environ.get("CLINIC_IVR_TRUNKS", "/app/config/trunks.json")


def _load(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


async def bootstrap(client: api.LiveKitAPI, data: dict) -> None:
    sip = client.sip
    password = os.environ.get("JIO_SIP_PASSWORD", "")

    inbound_data = data["inbound"]
    inbound = api.SIPInboundTrunkInfo(
        name=inbound_data["name"],
        numbers=inbound_data["numbers"],
        allowed_addresses=inbound_data.get("allowed_addresses", []),
        auth_username=inbound_data.get("auth_username", ""),
        auth_password=password if inbound_data.get("auth_username") else "",
    )
    inbound_id = ""
    for trunk in (await sip.list_inbound_trunk(api.ListSIPInboundTrunkRequest())).items:
        if trunk.name == inbound.name:
            inbound_id = trunk.sip_trunk_id
            break
    if inbound_id:
        await sip.update_inbound_trunk(inbound_id, inbound)
        logger.info("updated inbound trunk %s (%s)", inbound.name, inbound_id)
    else:
        created = await sip.create_inbound_trunk(api.CreateSIPInboundTrunkRequest(trunk=inbound))
        inbound_id = created.sip_trunk_id
        logger.info("created inbound trunk %s (%s)", inbound.name, inbound_id)

    outbound_data = data["outbound"]
    outbound = api.SIPOutboundTrunkInfo(
        name=outbound_data["name"],
        address=outbound_data["address"],
        numbers=outbound_data["numbers"],
        auth_username=outbound_data.get("auth_username", ""),
        auth_password=password if outbound_data.get("auth_username") else "",
    )
    outbound_id = ""
    for trunk in (await sip.list_outbound_trunk(api.ListSIPOutboundTrunkRequest())).items:
        if trunk.name == outbound.name:
            outbound_id = trunk.sip_trunk_id
            break
    if outbound_id:
        await sip.update_outbound_trunk(outbound_id, outbound)
        logger.info("updated outbound trunk %s (%s)", outbound.name, outbound_id)
    else:
        created = await sip.create_outbound_trunk(api.CreateSIPOutboundTrunkRequest(trunk=outbound))
        logger.info("created outbound trunk %s (%s)", outbound.name, created.sip_trunk_id)

    dispatch_data = data["dispatch"]
    rule = api.SIPDispatchRule(
        dispatch_rule_individual=api.SIPDispatchRuleIndividual(
            room_prefix=dispatch_data["room_prefix"],
        )
    )
    room_config = api.RoomConfiguration(
        agents=[api.RoomAgentDispatch(agent_name=dispatch_data["agent_name"])]
    )
    info = api.SIPDispatchRuleInfo(
        name=dispatch_data["name"],
        rule=rule,
        trunk_ids=[inbound_id],
        room_config=room_config,
        attributes=dispatch_data.get("attributes", {}),
    )
    rule_id = ""
    for existing in (await sip.list_dispatch_rule(api.ListSIPDispatchRuleRequest())).items:
        if existing.name == info.name:
            rule_id = existing.sip_dispatch_rule_id
            break
    if rule_id:
        await sip.update_dispatch_rule(rule_id, info)
        logger.info("updated dispatch rule %s (%s)", info.name, rule_id)
    else:
        created = await sip.create_dispatch_rule(
            api.CreateSIPDispatchRuleRequest(
                name=info.name,
                rule=rule,
                trunk_ids=[inbound_id],
                room_config=room_config,
                attributes=info.attributes,
            )
        )
        logger.info("created dispatch rule %s (%s)", info.name, created.sip_dispatch_rule_id)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    data = _load(TRUNKS_PATH)
    client = api.LiveKitAPI()
    try:
        for attempt in range(1, 31):
            try:
                await bootstrap(client, data)
                return
            except Exception as exc:  # noqa: BLE001 - the server may still be starting
                if attempt == 30:
                    raise
                logger.info("waiting for LiveKit (%s)", exc)
                await asyncio.sleep(2)
    finally:
        await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
