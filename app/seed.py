from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EquivalentPart, SparePart, UserNode
from app.services.matcher import SEED_EQUIVALENCE_GROUPS


async def seed_if_empty(db: AsyncSession) -> None:
    existing = (await db.execute(select(UserNode).limit(1))).scalar_one_or_none()
    if existing is not None:
        return

    for grp in SEED_EQUIVALENCE_GROUPS:
        for item in grp["items"]:
            db.add(
                EquivalentPart(
                    canonical_sku=item["sku"],
                    group_id=grp["group_id"],
                    brand=item["brand"],
                    category=grp["category"],
                    specs=grp["specs"],
                    aliases=item["aliases"],
                )
            )

    nodes = [
        UserNode(
            id="11111111-1111-1111-1111-111111111101",
            factory_name="Shree Gajanan Bearing & Mill Store",
            node_type="dealer",
            contact_number="+91-98222-11804",
            address="Shop 14, Hingna Road Industrial Market, Nagpur",
            lat=21.1242,
            lng=78.9912,
            location_source="seeded",
            location_verified=True,
        ),
        UserNode(
            id="11111111-1111-1111-1111-111111111102",
            factory_name="Nagpur Forge & Allied Works",
            node_type="factory",
            contact_number="+91-7104-238820",
            address="Plot E-19, MIDC Hingna, Nagpur",
            lat=21.1048,
            lng=78.9721,
        ),
        UserNode(
            id="11111111-1111-1111-1111-111111111103",
            factory_name="Orange City Packaging & Polymers",
            node_type="factory",
            contact_number="+91-7104-237711",
            address="Plot J-7, MIDC Hingna, Nagpur",
            lat=21.0935,
            lng=79.0045,
        ),
        UserNode(
            id="11111111-1111-1111-1111-111111111104",
            factory_name="Mahalaxmi Industrial Automation",
            node_type="dealer",
            contact_number="+91-98901-55210",
            address="Amravati Road, Wadi Naka, Nagpur",
            lat=21.1482,
            lng=78.9655,
        ),
        UserNode(
            id="11111111-1111-1111-1111-111111111105",
            factory_name="Central India Belting & Seals",
            node_type="repair_shop",
            contact_number="+91-94221-60891",
            address="Plot C-3, Hingna T-Point, Nagpur",
            lat=21.1210,
            lng=79.0278,
        ),
        UserNode(
            id="11111111-1111-1111-1111-111111111106",
            factory_name="Butibori Heavy Engineering Ltd",
            node_type="factory",
            contact_number="+91-7103-264019",
            address="Plot B-104, Five Star MIDC Butibori, Nagpur",
            lat=20.9234,
            lng=78.9438,
        ),
        UserNode(
            id="11111111-1111-1111-1111-111111111107",
            factory_name="Butibori Industrial Mart",
            node_type="dealer",
            contact_number="+91-97654-32109",
            address="Sector A-12, MIDC Butibori, Nagpur",
            lat=20.9310,
            lng=78.9490,
        ),
    ]
    db.add_all(nodes)
    await db.flush()

    parts = [
        SparePart(
            user_id=nodes[0].id,
            raw_text="SKF 6205-2RS Ball Brg",
            canonical_sku="SKF 6205-2RS",
            brand="SKF",
            category="Bearing",
            specs="25x52x15mm Deep Groove Ball Bearing, Double Seal",
            quantity=12,
            confidence=0.98,
        ),
        SparePart(
            user_id=nodes[0].id,
            raw_text="NBC 6205-2RS sealed",
            canonical_sku="NBC 6205-2RS",
            brand="NBC",
            category="Bearing",
            specs="25x52x15mm Deep Groove Ball Bearing, Double Seal",
            quantity=18,
            confidence=0.97,
        ),
        SparePart(
            user_id=nodes[1].id,
            raw_text="FAG 6205-2RSR rack 4",
            canonical_sku="FAG 6205-2RSR",
            brand="FAG",
            category="Bearing",
            specs="25x52x15mm Deep Groove Ball Bearing, Double Seal",
            quantity=6,
            confidence=0.96,
        ),
        SparePart(
            user_id=nodes[1].id,
            raw_text="SKF 6308-2Z motor bearing",
            canonical_sku="SKF 6308-2Z",
            brand="SKF",
            category="Bearing",
            specs="40x90x23mm Deep Groove Ball Bearing, Double Shield",
            quantity=3,
            confidence=0.95,
        ),
        SparePart(
            user_id=nodes[2].id,
            raw_text="Schneider LC1D32M7 32A 240V",
            canonical_sku="Schneider LC1D32M7",
            brand="Schneider",
            category="Contactor",
            specs="3-Pole Power Contactor, 32A AC-3, 240V AC Coil",
            quantity=2,
            confidence=0.99,
        ),
        SparePart(
            user_id=nodes[2].id,
            raw_text="Fenner B52 V-belt",
            canonical_sku="Fenner B52 V-Belt",
            brand="Fenner",
            category="V-Belt",
            specs="Classical Section B V-Belt, 52 inch (17x11mm)",
            quantity=8,
            confidence=0.97,
        ),
        SparePart(
            user_id=nodes[3].id,
            raw_text="Siemens 3RT2027-1AP00",
            canonical_sku="Siemens 3RT2027-1AP00",
            brand="Siemens",
            category="Contactor",
            specs="3-Pole Power Contactor, 32A AC-3, 240V AC Coil",
            quantity=5,
            confidence=0.98,
        ),
        SparePart(
            user_id=nodes[3].id,
            raw_text="Omron E2E-X5ME1 PNP",
            canonical_sku="Omron E2E-X5ME1",
            brand="Omron",
            category="Proximity Sensor",
            specs="M18 Inductive Proximity Sensor, 24V DC PNP NO",
            quantity=7,
            confidence=0.98,
        ),
        SparePart(
            user_id=nodes[4].id,
            raw_text="Gates B52 Hi-Power II",
            canonical_sku="Gates B52 Hi-Power II",
            brand="Gates",
            category="V-Belt",
            specs="Classical Section B V-Belt, 52 inch (17x11mm)",
            quantity=14,
            confidence=0.96,
        ),
        SparePart(
            user_id=nodes[5].id,
            raw_text="FAG 6308-2ZR",
            canonical_sku="FAG 6308-2ZR",
            brand="FAG",
            category="Bearing",
            specs="40x90x23mm Deep Groove Ball Bearing, Double Shield",
            quantity=4,
            confidence=0.97,
        ),
        SparePart(
            user_id=nodes[6].id,
            raw_text="L&T MNX-32 240V",
            canonical_sku="L&T MNX-32",
            brand="L&T",
            category="Contactor",
            specs="3-Pole Power Contactor, 32A AC-3, 240V AC Coil",
            quantity=9,
            confidence=0.98,
        ),
    ]
    db.add_all(parts)
    await db.commit()
