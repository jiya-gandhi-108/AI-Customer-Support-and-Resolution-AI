"""Reproducible demo workspace.

    python -m app.seed            # create (or recreate) the demo workspace
    python -m app.seed --check    # print counts only

All records are flagged `is_demo=True` and live in a dedicated workspace marked `is_demo`, so they never mix
with real business data. Content is generated from a fixed random seed; timestamps are anchored to the time the
seed runs so the demo always looks current.
"""

import argparse
import asyncio
import random
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, select

from app.core.security import hash_password
from app.db.session import dispose_engine, get_sessionmaker
from app.knowledge.ingest import ingest_document, storage_path
from app.models import (
    Conversation,
    Customer,
    InternalNote,
    KnowledgeDocument,
    Message,
    Order,
    Organization,
    OrganizationMember,
    Product,
    Subscription,
    Ticket,
    TicketEvent,
    User,
)
from app.models.enums import (
    AIHandlingStatus,
    Channel,
    ConversationStatus,
    CustomerStatus,
    DocumentType,
    HandlingMode,
    MessageSender,
    OrderStatus,
    Priority,
    RoleName,
    Sentiment,
    SubscriptionStatus,
    TicketStatus,
)
from app.services.workspaces import create_workspace

SEED = 20261206
DEMO_SLUG_PREFIX = "lumen-home-demo"
DEMO_PASSWORD = "ResolveAI-demo-2026"
DEMO_USERS = [
    ("demo@resolveai.dev", "Jiya Gandhi", RoleName.OWNER),
    ("manager@resolveai.dev", "Mia Chen", RoleName.SUPPORT_MANAGER),
    ("arun@resolveai.dev", "Arun Mehta", RoleName.SUPPORT_AGENT),
    ("sofia@resolveai.dev", "Sofía Martín", RoleName.SUPPORT_AGENT),
    ("viewer@resolveai.dev", "Victor Hale", RoleName.VIEWER),
]

FIRST = [
    "Aarav",
    "Priya",
    "Liam",
    "Olivia",
    "Mateo",
    "Lucía",
    "Noah",
    "Emma",
    "Yusuf",
    "Fatima",
    "Lukas",
    "Mia",
    "Chloé",
    "Hugo",
    "João",
    "Ana",
    "Rohan",
    "Isha",
    "Ethan",
    "Ava",
    "Omar",
    "Layla",
    "Felix",
    "Hannah",
    "Diego",
    "Valentina",
    "Arjun",
    "Sneha",
    "Lucas",
    "Sofia",
    "Karim",
    "Nadia",
    "Ben",
    "Grace",
    "Pedro",
    "Beatriz",
    "Vikram",
    "Meera",
    "Leon",
    "Clara",
]
LAST = [
    "Sharma",
    "Patel",
    "Smith",
    "Johnson",
    "García",
    "López",
    "Brown",
    "Wilson",
    "Khan",
    "Al-Sayed",
    "Müller",
    "Schmidt",
    "Dubois",
    "Martin",
    "Silva",
    "Costa",
    "Gupta",
    "Iyer",
    "Davis",
    "Taylor",
    "Haddad",
    "Nasser",
    "Weber",
    "Becker",
    "Torres",
    "Ramírez",
    "Reddy",
    "Nair",
    "Oliveira",
    "Ferreira",
]
LANG_BY_FIRST = {
    "Mateo": "es",
    "Lucía": "es",
    "Diego": "es",
    "Valentina": "es",
    "Yusuf": "ar",
    "Fatima": "ar",
    "Omar": "ar",
    "Layla": "ar",
    "Karim": "ar",
    "Nadia": "ar",
    "Lukas": "de",
    "Felix": "de",
    "Hannah": "de",
    "Leon": "de",
    "Chloé": "fr",
    "Hugo": "fr",
    "Clara": "fr",
    "João": "pt",
    "Ana": "pt",
    "Pedro": "pt",
    "Beatriz": "pt",
    "Lucas": "pt",
    "Rohan": "hi",
    "Isha": "hi",
    "Vikram": "hi",
    "Meera": "hi",
    "Arjun": "hi",
    "Sneha": "hi",
}

PRODUCTS = [
    ("LH-LAMP-01", "Arc Floor Lamp", "Lighting", "129.00"),
    ("LH-LAMP-02", "Halo Desk Lamp", "Lighting", "59.00"),
    ("LH-BULB-10", "Smart Bulb 4-Pack", "Lighting", "39.99"),
    ("LH-SOFA-01", "Linen 3-Seat Sofa", "Furniture", "899.00"),
    ("LH-CHAIR-02", "Oak Dining Chair", "Furniture", "149.00"),
    ("LH-TBL-03", "Walnut Coffee Table", "Furniture", "349.00"),
    ("LH-RUG-01", "Wool Area Rug 5x8", "Textiles", "229.00"),
    ("LH-THRW-02", "Cotton Throw Blanket", "Textiles", "45.00"),
    ("LH-PILL-03", "Linen Cushion Cover", "Textiles", "24.00"),
    ("LH-MUG-01", "Stoneware Mug Set", "Kitchen", "36.00"),
    ("LH-PAN-02", "Cast Iron Skillet", "Kitchen", "54.00"),
    ("LH-KNF-03", "Chef Knife 8in", "Kitchen", "79.00"),
    ("LH-DIFF-01", "Aroma Diffuser", "Wellness", "49.00"),
    ("LH-CNDL-02", "Soy Candle Trio", "Wellness", "32.00"),
    ("LH-SHLF-01", "Floating Shelf Set", "Storage", "68.00"),
    ("LH-BSKT-02", "Seagrass Basket", "Storage", "29.00"),
    ("LH-HUB-01", "Lumen Smart Hub", "Smart Home", "99.00"),
    ("LH-PLUG-02", "Smart Plug Duo", "Smart Home", "34.00"),
    ("LH-CAM-03", "Indoor Camera", "Smart Home", "79.00"),
    ("LH-MIRR-01", "Round Wall Mirror", "Decor", "119.00"),
]
PLANS = [("Lumen Care Basic", "4.99"), ("Lumen Care Plus", "9.99"), ("Smart Home Pro", "14.99")]

# (category, priority, subject, opening customer message, language)
SCENARIOS = [
    (
        "missing_delivery",
        Priority.HIGH,
        "Order not received",
        "i havnt recived my order {order} its been 2 weeks",
        "en",
    ),
    ("refund", Priority.NORMAL, "Refund status", "whr is my refnd?? returned the lamp last week", "en"),
    (
        "damaged_product",
        Priority.HIGH,
        "Item arrived damaged",
        "item is damagd, the mirror came cracked. order {order}",
        "en",
    ),
    ("account_access", Priority.HIGH, "Account blocked", "my accnt is blokd cant login since morning", "en"),
    (
        "technical_issue",
        Priority.NORMAL,
        "Smart hub stopped working",
        "its not workng after updte. hub light just blinks red",
        "en",
    ),
    ("duplicate_payment", Priority.CRITICAL, "Charged twice", "you chrgd me twise for {order}!!! fix this now", "en"),
    ("complaint", Priority.HIGH, "Repeated issue", "i already told u this yesterday, nobody is helping me", "en"),
    (
        "delayed_delivery",
        Priority.NORMAL,
        "Delivery delayed",
        "Hi, my order {order} was supposed to arrive Monday. Any update?",
        "en",
    ),
    ("return", Priority.LOW, "Return request", "Can I return the rug? It doesn't match the room. Order {order}", "en"),
    ("exchange", Priority.NORMAL, "Exchange size", "want to exchnge the cushion covers for the bigger size pls", "en"),
    (
        "subscription_cancellation",
        Priority.NORMAL,
        "Cancel subscription",
        "pls cancel my care plan, dont need it anymore",
        "en",
    ),
    ("product_inquiry", Priority.LOW, "Product question", "does the arc lamp work with 3 way bulbs?", "en"),
    (
        "incorrect_product",
        Priority.NORMAL,
        "Wrong item received",
        "got the walnut table but i orderd oak. {order}",
        "en",
    ),
    ("billing", Priority.NORMAL, "Invoice request", "need a GST invoice for order {order} for my company", "en"),
    (
        "missing_delivery",
        Priority.HIGH,
        "Pedido no recibido",
        "Hola, no he recibido mi pedido {order}. ¿Dónde está?",
        "es",
    ),
    (
        "refund",
        Priority.NORMAL,
        "Remboursement",
        "Bonjour, je n'ai toujours pas reçu mon remboursement pour {order}.",
        "fr",
    ),
    (
        "damaged_product",
        Priority.HIGH,
        "Beschädigte Lieferung",
        "Die Lampe kam kaputt an. Bestellung {order}. Was nun?",
        "de",
    ),
    ("delayed_delivery", Priority.NORMAL, "Entrega atrasada", "Meu pedido {order} está atrasado, quando chega?", "pt"),
    ("refund", Priority.NORMAL, "استرداد المبلغ", "لم أستلم المبلغ المسترد للطلب {order} حتى الآن", "ar"),
    ("missing_delivery", Priority.HIGH, "ऑर्डर नहीं मिला", "मेरा ऑर्डर {order} अभी तक नहीं आया है", "hi"),
    (
        "refund",
        Priority.NORMAL,
        "Refund kab milega",
        "bhai mera refund kab aayega? order {order} return kar diya tha",
        "hi",
    ),
    (
        "technical_issue",
        Priority.NORMAL,
        "Camera offline",
        "camera keeps going offline every few hours, tried restarting",
        "en",
    ),
    ("payment_issue", Priority.HIGH, "Payment failed", "payment failed but money got deducted from my bank", "en"),
    (
        "login_issue",
        Priority.NORMAL,
        "Password reset email",
        "not getting the password reset email, checked spam too",
        "en",
    ),
    ("feature_request", Priority.LOW, "Feature idea", "would love if the hub app had a vacation mode", "en"),
    ("general_inquiry", Priority.LOW, "Store hours", "r u open on sunday for pickups?", "en"),
]
AGENT_REPLIES = {
    "en": "Thanks for reaching out — I'm looking into this for you now.",
    "es": "Gracias por escribirnos. Estoy revisando su pedido ahora mismo.",
    "fr": "Merci pour votre message. Je vérifie cela tout de suite.",
    "de": "Vielen Dank für Ihre Nachricht. Ich prüfe das sofort.",
    "pt": "Obrigado pelo contato. Estou verificando agora mesmo.",
    "ar": "شكراً لتواصلك معنا. أتحقق من ذلك الآن.",
    "hi": "संपर्क करने के लिए धन्यवाद। मैं अभी इसकी जाँच कर रहा हूँ।",
}
DEMO_KNOWLEDGE = [
    (
        "Returns and Refunds Policy",
        "returns",
        DocumentType.MARKDOWN,
        """# Returns and Refunds Policy

## Return window
Most items can be returned within 30 days of delivery. Smart home devices (hub, plugs, cameras) can be returned within 14 days.
Items must be unused and in their original packaging, except when they arrived damaged.

## Damaged or wrong items
If an item arrives damaged or you received the wrong item, tell us within 30 days of delivery. A photo helps us resolve it faster.
We will offer a replacement or a full refund, including shipping.

## Lost parcels
If the carrier reports a parcel as lost, we refund the order in full or send a replacement, whichever you prefer.

## Refund timing
Refunds go back to the original payment method. Card refunds usually appear within 5-7 business days after approval.

## International returns
International return shipping is paid by the customer unless the item arrived damaged or was sent in error.
""",
    ),
    (
        "Shipping and Delivery",
        "shipping",
        DocumentType.MARKDOWN,
        """# Shipping and Delivery

## Processing time
Orders are packed and handed to the carrier within 1-2 business days.

## Delivery times
Standard delivery takes 3-6 business days. Furniture ships separately and can take up to 10 business days.

## Delays
If your order is more than 7 days past its estimated delivery date, contact us and we will investigate with the carrier
or arrange a refund.

## Carriers
We ship with UPS, FedEx, DHL and BlueDart depending on your location. Tracking links are emailed when the order ships.
""",
    ),
    (
        "Store FAQ",
        "store",
        DocumentType.FAQ,
        """Q: Are you open on Sundays for pickups?
A: Yes. Store pickups are available on Sundays from 10am to 4pm.
Q: Do you offer gift wrapping?
A: Yes, gift wrapping is available at checkout for a small fee.
Q: How do I get a GST or VAT invoice?
A: Invoices are emailed with every order confirmation. Reply to the confirmation email to request a business invoice with your tax ID.
Q: Can I change my delivery address after ordering?
A: Address changes are possible until the order ships. Contact us with your order number as soon as possible.
""",
    ),
    (
        "Smart Home Troubleshooting",
        "technical",
        DocumentType.MARKDOWN,
        """# Smart Home Troubleshooting

## Hub light blinking red after an update
A blinking red light means the hub lost its network connection after updating. Unplug the hub for 30 seconds, plug it back in,
and wait two minutes. If it still blinks red, hold the reset button for 10 seconds and set it up again in the app.

## Camera keeps going offline
Make sure the camera is within range of your Wi-Fi router and on the 2.4 GHz network. Disable battery saver in the app.

## Smart bulbs not responding
Turn the light switch off and on five times to put the bulb into pairing mode, then add it again in the app.
""",
    ),
    (
        "Lumen Care Plans",
        "subscriptions",
        DocumentType.MARKDOWN,
        """# Lumen Care Plans

## Plans
Lumen Care Basic costs 4.99 per month, Lumen Care Plus 9.99 per month and Smart Home Pro 14.99 per month.

## Cancelling a plan
You can cancel a care plan at any time. Cancellation takes effect at the end of the current billing period, and no partial refunds
are given for the remaining days.
""",
    ),
]

FOLLOW_UPS = ["ok thx", "any update?", "yes that one", "same issue again", "I already sent the photos", "ok"]


# Questions run through the real AI pipeline at seed time, so the Knowledge Gaps and AI Quality pages show what the
# system actually did with them (no hand-written analytics). Some are answerable from the demo knowledge base, some
# are deliberately not. (days_ago, language, text)
DEMO_AI_QUESTIONS = [
    (20, "en", "who pays for return shipping on international orders?"),
    (19, "en", "do gift cards expire?"),
    (18, "en", "do you price match if I find the lamp cheaper elsewhere?"),
    (17, "en", "can I pick up my order from your store?"),
    (16, "en", "do you offer gift wrapping?"),
    (15, "en", "is there an assembly service for the walnut coffee table?"),
    (14, "en", "how long is the warranty on the arc floor lamp?"),
    (13, "en", "do gift cards ever expire or lose value?"),
    (12, "es", "¿hacen igualación de precios si lo encuentro más barato?"),
    (11, "en", "what does the lumen care plan cover?"),
    (10, "en", "price match policy for cheaper offers from other stores?"),
    (9, "en", "can I get assembly service for furniture I bought?"),
    (8, "en", "how do I reset my smart hub?"),
    (7, "en", "warranty length for floor lamps?"),
    (6, "en", "do you ship to Canada?"),
    (5, "en", "can I store pickup orders the same day?"),
    (4, "en", "how long do refunds take to show up?"),
    (3, "en", "gift card expiry date?"),
    (2, "en", "do you price match?"),
    (1, "en", "is assembly included with the coffee table?"),
]


async def _seed_ai_history(org_id, customer_ids: list, now: datetime) -> int:
    """Run demo questions through the real pipeline, then date them across the last three weeks."""
    from sqlalchemy import update

    from app.ai.runtime import run_message
    from app.models import (
        AgentExecution,
        AgentTrace,
        KnowledgeGapEvent,
        KnowledgeGapRecord,
        ResponseQualityScore,
        ToolCall,
    )

    created = []
    async with get_sessionmaker()() as db:
        for i, (days_ago, lang, text_) in enumerate(DEMO_AI_QUESTIONS):
            conv = Conversation(
                organization_id=org_id,
                is_demo=True,
                customer_id=customer_ids[i % len(customer_ids)],
                channel=Channel.WIDGET,
                status=ConversationStatus.OPEN,
                handling_mode=HandlingMode.AI,
                priority=Priority.NORMAL,
                subject=text_[:80].capitalize(),
                language=lang,
                created_at=now - timedelta(days=days_ago, hours=3),
                last_message_at=now - timedelta(days=days_ago, hours=3),
            )
            db.add(conv)
            await db.flush()
            msg = Message(
                organization_id=org_id,
                conversation_id=conv.id,
                sender_type=MessageSender.CUSTOMER,
                original_text=text_,
                created_at=now - timedelta(days=days_ago, hours=3),
            )
            db.add(msg)
            await db.flush()
            created.append((days_ago, conv.id, msg.id))
        await db.commit()
    for _, conv_id, msg_id in created:
        await run_message(org_id, conv_id, msg_id)
    # Date what the pipeline produced to when the question was asked (minutes later), for realistic trends.
    async with get_sessionmaker()() as db:
        for days_ago, conv_id, _ in created:
            at = now - timedelta(days=days_ago, hours=3) + timedelta(minutes=1)
            # Shift every record of this run by the same offset, so the audit timeline keeps its real order.
            # (Audit log entries are append-only and keep their true write time.)
            ran = await db.scalar(
                select(func.min(AgentExecution.started_at)).where(AgentExecution.conversation_id == conv_id)
            )
            shift = (at - ran) if ran else timedelta(0)
            ex_ids = select(AgentExecution.id).where(AgentExecution.conversation_id == conv_id)
            await db.execute(
                update(AgentTrace)
                .where(AgentTrace.execution_id.in_(ex_ids))
                .values(started_at=AgentTrace.started_at + shift)
            )
            await db.execute(
                update(AgentExecution)
                .where(AgentExecution.conversation_id == conv_id)
                .values(started_at=AgentExecution.started_at + shift, finished_at=AgentExecution.finished_at + shift)
            )
            await db.execute(
                update(ToolCall)
                .where(ToolCall.conversation_id == conv_id)
                .values(created_at=ToolCall.created_at + shift)
            )
            await db.execute(
                update(KnowledgeGapEvent)
                .where(KnowledgeGapEvent.conversation_id == conv_id)
                .values(created_at=KnowledgeGapEvent.created_at + shift)
            )
            await db.execute(
                update(ResponseQualityScore)
                .where(ResponseQualityScore.conversation_id == conv_id)
                .values(created_at=ResponseQualityScore.created_at + shift)
            )
            await db.execute(
                update(Message)
                .where(Message.conversation_id == conv_id, Message.sender_type != MessageSender.CUSTOMER)
                .values(created_at=Message.created_at + shift)
            )
            await db.execute(update(Conversation).where(Conversation.id == conv_id).values(last_message_at=at))
            await db.execute(update(Ticket).where(Ticket.conversation_id == conv_id).values(is_demo=True))
        for gap in (
            await db.scalars(select(KnowledgeGapRecord).where(KnowledgeGapRecord.organization_id == org_id))
        ).all():
            times = (
                await db.execute(
                    select(func.min(KnowledgeGapEvent.created_at), func.max(KnowledgeGapEvent.created_at)).where(
                        KnowledgeGapEvent.gap_id == gap.id
                    )
                )
            ).one()
            if times[0]:
                gap.first_seen_at, gap.last_seen_at = times
        await db.commit()
    return len(created)


async def _seed_operations(org_id, owner_id) -> dict:
    """Enable a few automation templates and run a real SLA sweep so statuses and risk are computed, not invented."""
    from app.automation.schema import TEMPLATES
    from app.models import AutomationRule
    from app.sla.engine import sweep_org

    async with get_sessionmaker()() as db:
        for i, key in enumerate(
            ("escalate_critical_complaints", "assign_delivery", "notify_sla_risk", "recommend_articles")
        ):
            t = next(x for x in TEMPLATES if x["key"] == key)
            db.add(
                AutomationRule(
                    organization_id=org_id,
                    name=t["name"],
                    description=t["description"],
                    trigger=t["trigger"],
                    conditions=t["conditions"],
                    actions=t["actions"],
                    run_order=(i + 1) * 10,
                    created_by_id=owner_id,
                )
            )
        org = await db.get(Organization, org_id)
        org.settings = {**(org.settings or {}), "sla": {"agent_capacity": 12}}
        # Website widget: branded and restricted to an example storefront; still in test mode until a real site is added.
        from app.models import WidgetConfiguration

        cfg = await db.scalar(select(WidgetConfiguration).where(WidgetConfiguration.organization_id == org_id))
        if cfg is not None:
            cfg.title = "Lumen Home Help"
            cfg.welcome_message = "Hi! I'm Lumen's assistant. Ask about orders, delivery, returns or our products."
            cfg.brand_color = "#0F766E"
            cfg.allowed_origins = ["https://www.lumenhome.example"]
            cfg.escalation_contact = "help@lumenhome.example"
            cfg.business_hours = {d: [["09:00", "18:00"]] for d in ("mon", "tue", "wed", "thu", "fri")}
            cfg.test_mode = True
        result = await sweep_org(db, org)
        await db.commit()
    return result


async def _seed_evaluation(org_id, owner_id) -> None:
    """Run the real understanding evaluation once so Analytics → AI shows measured intent/entity accuracy."""
    from app.api.routes.analytics import _evaluate
    from app.models import EvaluationRun

    async with get_sessionmaker()() as db:
        run = EvaluationRun(
            organization_id=org_id,
            name="Understanding evaluation",
            run_type="understanding",
            dataset_version="understanding_v2",
            status="running",
            model_config_={"provider": "heuristic", "model": "rules-v1", "requested_by": str(owner_id)},
            started_at=datetime.now(UTC),
        )
        db.add(run)
        await db.commit()
        run_id = run.id
    await _evaluate(run_id)


async def _clear_existing(db) -> None:
    orgs = (
        await db.scalars(
            select(Organization).where(Organization.slug.like(f"{DEMO_SLUG_PREFIX}%"), Organization.is_demo.is_(True))
        )
    ).all()
    for org in orgs:
        # Audit rows are append-only by design; demo workspaces are replaced by creating a fresh one.
        org.slug = f"archived-{org.slug}-{uuid.uuid4().hex[:6]}"
        await db.execute(delete(OrganizationMember).where(OrganizationMember.organization_id == org.id))


async def seed() -> dict:
    rng = random.Random(SEED)
    now = datetime.now(UTC).replace(microsecond=0)
    async with get_sessionmaker()() as db:
        await _clear_existing(db)
        users: dict[str, User] = {}
        for email, name, _ in DEMO_USERS:
            u = await db.scalar(select(User).where(User.email == email))
            if u is None:
                u = User(email=email, full_name=name, password_hash=hash_password(DEMO_PASSWORD))
                db.add(u)
                await db.flush()
            users[email] = u
        owner = users[DEMO_USERS[0][0]]
        org = await create_workspace(db, name="Lumen Home (Demo)", owner=owner, is_demo=True, timezone="Asia/Kolkata")
        org.default_handling_mode = "copilot"
        for email, _, role in DEMO_USERS[1:]:
            db.add(OrganizationMember(organization_id=org.id, user_id=users[email].id, role=role))
        agents = [
            users[e].id
            for e, _, r in DEMO_USERS
            if r in (RoleName.OWNER, RoleName.SUPPORT_AGENT, RoleName.SUPPORT_MANAGER)
        ]

        products = []
        for sku, name, cat, price in PRODUCTS:
            p = Product(
                organization_id=org.id,
                sku=sku,
                name=name,
                category=cat,
                price=Decimal(price),
                is_demo=True,
                return_window_days=30 if cat != "Smart Home" else 14,
            )
            db.add(p)
            products.append(p)

        customers = []
        for i in range(42):
            first, last = FIRST[i % len(FIRST)], LAST[(i * 7) % len(LAST)]
            registered = now - timedelta(days=rng.randint(30, 900))
            c = Customer(
                organization_id=org.id,
                is_demo=True,
                external_id=f"CUST-{5000 + i}",
                name=f"{first} {last}",
                email=f"{first.lower()}.{last.lower().replace('-', '')}{i}@example.com".encode(
                    "ascii", "ignore"
                ).decode(),
                phone=f"+1-555-{rng.randint(100, 999)}-{rng.randint(1000, 9999)}",
                status=CustomerStatus.VIP if i % 11 == 0 else CustomerStatus.ACTIVE,
                tags=(["vip"] if i % 11 == 0 else []) + (["wholesale"] if i % 13 == 5 else []),
                preferred_language=LANG_BY_FIRST.get(first, "en"),
                registered_at=registered,
            )
            db.add(c)
            customers.append(c)
        await db.flush()

        orders_by_customer: dict[uuid.UUID, list[Order]] = {}
        n = 10480
        for c in customers:
            for _ in range(rng.randint(1, 4)):
                n += 1
                items = rng.sample(products, rng.randint(1, 3))
                lines = [
                    {
                        "product_id": str(p.id),
                        "sku": p.sku,
                        "name": p.name,
                        "quantity": rng.randint(1, 2),
                        "unit_price": str(p.price),
                    }
                    for p in items
                ]
                total = sum(Decimal(li["unit_price"]) * li["quantity"] for li in lines)
                placed = now - timedelta(days=rng.randint(1, 120), hours=rng.randint(0, 23))
                status = rng.choices(
                    [
                        OrderStatus.DELIVERED,
                        OrderStatus.IN_TRANSIT,
                        OrderStatus.SHIPPED,
                        OrderStatus.DELAYED,
                        OrderStatus.PROCESSING,
                        OrderStatus.REFUNDED,
                        OrderStatus.LOST,
                    ],
                    weights=[55, 12, 8, 8, 7, 7, 3],
                )[0]
                shipped = placed + timedelta(days=1) if status != OrderStatus.PROCESSING else None
                o = Order(
                    organization_id=org.id,
                    is_demo=True,
                    customer_id=c.id,
                    order_number=f"ORD-{n}",
                    status=status,
                    total_amount=total,
                    line_items=lines,
                    placed_at=placed,
                    shipped_at=shipped,
                    carrier=rng.choice(["UPS", "FedEx", "DHL", "BlueDart"]) if shipped else None,
                    tracking_number=f"TRK{rng.randint(10**9, 10**10 - 1)}" if shipped else None,
                    estimated_delivery_at=placed + timedelta(days=6),
                    delivered_at=placed + timedelta(days=rng.randint(3, 7))
                    if status == OrderStatus.DELIVERED
                    else None,
                    refunded_amount=total if status == OrderStatus.REFUNDED else Decimal("0"),
                    payment_transaction_ids=[f"txn_{uuid.UUID(int=rng.getrandbits(128)).hex[:16]}"],
                    shipping_address={
                        "city": rng.choice(["Austin", "Pune", "Madrid", "Lyon", "Berlin", "Porto", "Dubai"])
                    },
                )
                db.add(o)
                orders_by_customer.setdefault(c.id, []).append(o)
            if rng.random() < 0.4:
                plan, amount = rng.choice(PLANS)
                started = now - timedelta(days=rng.randint(20, 400))
                cancelled = rng.random() < 0.25
                db.add(
                    Subscription(
                        organization_id=org.id,
                        is_demo=True,
                        customer_id=c.id,
                        subscription_number=f"SUB-{c.external_id[5:]}",
                        plan_name=plan,
                        amount=Decimal(amount),
                        started_at=started,
                        status=SubscriptionStatus.CANCELLED if cancelled else SubscriptionStatus.ACTIVE,
                        cancelled_at=started + timedelta(days=rng.randint(10, 60)) if cancelled else None,
                        current_period_end=now + timedelta(days=rng.randint(1, 30)),
                    )
                )
        await db.flush()

        ticket_no = 1000
        conv_count = ticket_count = 0
        statuses_closed = [TicketStatus.RESOLVED, TicketStatus.CLOSED]
        for i in range(76):
            cat, prio, subject, opener, lang = SCENARIOS[i % len(SCENARIOS)]
            pool = [c for c in customers if (c.preferred_language or "en") == lang] or customers
            cust = pool[i % len(pool)]
            order = rng.choice(orders_by_customer[cust.id])
            is_closed_case = rng.random() < 0.45
            if is_closed_case:  # older, finished cases
                created = now - timedelta(days=rng.randint(2, 45), hours=rng.randint(0, 23), minutes=rng.randint(0, 59))
            else:  # the live queue: mostly recent, a few aging items
                created = now - timedelta(
                    hours=rng.choice(
                        [
                            rng.randint(0, 2),
                            rng.randint(0, 3),
                            rng.randint(1, 5),
                            rng.randint(3, 10),
                            rng.randint(10, 40),
                        ]
                    ),
                    minutes=rng.randint(0, 59),
                )
            text = opener.format(order=order.order_number)
            has_conv = i < 40
            conv = None
            if has_conv:
                mode = [HandlingMode.AI, HandlingMode.COPILOT, HandlingMode.HUMAN][i % 3]
                cstatus = rng.choices(
                    [
                        ConversationStatus.OPEN,
                        ConversationStatus.WAITING_FOR_AGENT,
                        ConversationStatus.WAITING_FOR_CUSTOMER,
                        ConversationStatus.ESCALATED,
                        ConversationStatus.RESOLVED,
                        ConversationStatus.ARCHIVED,
                    ],
                    weights=[10, 20, 20, 12, 30, 8],
                )[0]
                sentiment = (
                    Sentiment.HIGHLY_FRUSTRATED
                    if cat in ("complaint", "duplicate_payment")
                    else rng.choice([Sentiment.NEUTRAL, Sentiment.NEGATIVE, Sentiment.NEUTRAL, Sentiment.POSITIVE])
                )
                conv = Conversation(
                    organization_id=org.id,
                    is_demo=True,
                    customer_id=cust.id,
                    channel=rng.choice([Channel.WIDGET, Channel.WIDGET, Channel.EMAIL]),
                    status=cstatus,
                    handling_mode=mode,
                    priority=prio,
                    sentiment=sentiment,
                    category=cat,
                    subject=subject,
                    language=lang,
                    created_at=created,
                    assigned_agent_id=None
                    if cstatus == ConversationStatus.WAITING_FOR_AGENT and i % 2
                    else rng.choice(agents),
                    escalation_reason="Customer requested a human after repeated issue"
                    if cstatus == ConversationStatus.ESCALATED
                    else None,
                )
                db.add(conv)
                await db.flush()
                t = created
                thread = [(MessageSender.CUSTOMER, text, None)]
                responder = MessageSender.AI if mode == HandlingMode.AI else MessageSender.AGENT
                thread.append(
                    (
                        responder,
                        AGENT_REPLIES[lang],
                        None if responder == MessageSender.AI else conv.assigned_agent_id or agents[0],
                    )
                )
                if rng.random() < 0.6:
                    thread.append((MessageSender.CUSTOMER, rng.choice(FOLLOW_UPS), None))
                if cstatus == ConversationStatus.RESOLVED:
                    thread.append(
                        (
                            responder,
                            AGENT_REPLIES[lang]
                            if lang != "en"
                            else "This is now sorted. Anything else I can help with?",
                            None if responder == MessageSender.AI else conv.assigned_agent_id or agents[0],
                        )
                    )
                for sender, body, uid in thread:
                    t = min(t + timedelta(minutes=rng.randint(2, 40)), now - timedelta(minutes=1))
                    db.add(
                        Message(
                            organization_id=org.id,
                            conversation_id=conv.id,
                            sender_type=sender,
                            sender_user_id=uid,
                            original_text=body,
                            language=lang,
                            created_at=t,
                            is_mixed_language=(lang == "hi" and body.isascii()),
                            ai_annotations={"seeded_demo": True} if sender == MessageSender.AI else None,
                        )
                    )
                    if sender != MessageSender.CUSTOMER and conv.first_response_at is None:
                        conv.first_response_at = t
                conv.last_message_at = t
                conv.unread_count = (
                    1 if thread[-1][0] == MessageSender.CUSTOMER and cstatus != ConversationStatus.RESOLVED else 0
                )
                conv.resolved_at = t if cstatus in (ConversationStatus.RESOLVED, ConversationStatus.ARCHIVED) else None
                # Demo workspace only (fictional data): ratings as if customers rated in the widget after resolution.
                if conv.resolved_at and rng.random() < 0.75:
                    conv.csat_score = rng.choice([2, 3, 4, 4, 5, 5, 5])
                    conv.csat_submitted_at = conv.resolved_at + timedelta(minutes=rng.randint(3, 120))
                conv_count += 1

            if i < 72:  # tickets
                ticket_no += 1
                tstatus = (
                    TicketStatus.ESCALATED
                    if conv and conv.status == ConversationStatus.ESCALATED
                    else TicketStatus.RESOLVED
                    if conv and conv.status in (ConversationStatus.RESOLVED, ConversationStatus.ARCHIVED)
                    else rng.choice(
                        [
                            TicketStatus.NEW,
                            TicketStatus.OPEN,
                            TicketStatus.IN_PROGRESS,
                            TicketStatus.WAITING_FOR_CUSTOMER,
                            TicketStatus.WAITING_FOR_INTERNAL,
                            TicketStatus.RESOLVED,
                            TicketStatus.CLOSED,
                        ]
                    )
                )
                assignee = (
                    None if tstatus == TicketStatus.NEW else (conv.assigned_agent_id if conv else rng.choice(agents))
                )
                # Most finished tickets resolve inside the SLA window; some run over (real breaches exist).
                resolved = (
                    created + timedelta(hours=rng.choice([1, 1, 2, 2, 3, 3, 4, 6, 10, 30]), minutes=rng.randint(0, 59))
                    if tstatus in statuses_closed
                    else None
                )
                ai_status = (
                    AIHandlingStatus.AI_RESOLVED
                    if conv and conv.handling_mode == HandlingMode.AI and tstatus in statuses_closed
                    else AIHandlingStatus.ESCALATED
                    if tstatus == TicketStatus.ESCALATED
                    else AIHandlingStatus.AI_HANDLING
                    if conv and conv.handling_mode == HandlingMode.AI
                    else AIHandlingStatus.NOT_HANDLED
                )
                tk = Ticket(
                    organization_id=org.id,
                    is_demo=True,
                    number=ticket_no,
                    customer_id=cust.id,
                    conversation_id=conv.id if conv else None,
                    subject=subject,
                    description=text,
                    category=cat,
                    priority=prio,
                    status=tstatus,
                    assigned_agent_id=assignee,
                    ai_handling_status=ai_status,
                    tags=[lang] if lang != "en" else [],
                    created_at=created,
                    resolved_at=resolved,
                    closed_at=resolved if tstatus == TicketStatus.CLOSED else None,
                    first_response_at=conv.first_response_at
                    if conv
                    else created + timedelta(minutes=rng.randint(5, 300)),
                )
                db.add(tk)
                await db.flush()
                db.add(
                    TicketEvent(
                        organization_id=org.id,
                        ticket_id=tk.id,
                        actor_type="system",
                        event_type="created",
                        to_value=TicketStatus.NEW.value,
                        created_at=created,
                        data={"seeded_demo": True},
                    )
                )
                if tstatus != TicketStatus.NEW:
                    db.add(
                        TicketEvent(
                            organization_id=org.id,
                            ticket_id=tk.id,
                            actor_type="system",
                            event_type="status_changed",
                            from_value=TicketStatus.NEW.value,
                            to_value=tstatus.value,
                            created_at=resolved or created + timedelta(minutes=30),
                            data={"seeded_demo": True},
                        )
                    )
                if i % 9 == 0:
                    db.add(
                        InternalNote(
                            organization_id=org.id,
                            ticket_id=tk.id,
                            author_user_id=agents[0],
                            body="Checked carrier portal — package shows exception scan.",
                            created_at=created + timedelta(hours=1),
                        )
                    )
                ticket_count += 1
            cust.last_interaction_at = max(cust.last_interaction_at or created, created)

        # Apply default-policy SLA due dates from each ticket's creation time.
        from app.services.tickets import apply_sla_targets

        for tk in (await db.scalars(select(Ticket).where(Ticket.organization_id == org.id))).all():
            await apply_sla_targets(db, tk)
            if tk.status in statuses_closed:
                tk.sla_status = (
                    "met"
                    if tk.resolved_at and tk.resolution_due_at and tk.resolved_at <= tk.resolution_due_at
                    else "breached"
                )
            elif tk.resolution_due_at and tk.resolution_due_at < now:
                tk.sla_status = "breached"
        doc_ids = []
        for title, category, dtype, body in DEMO_KNOWLEDGE:
            doc = KnowledgeDocument(
                organization_id=org.id,
                title=title,
                category=category,
                doc_type=dtype,
                language="en",
                is_demo=True,
                uploaded_by_id=owner.id,
                content_text=body if dtype == DocumentType.FAQ else None,
                file_name=None if dtype == DocumentType.FAQ else f"{title.lower().replace(' ', '-')}.md",
            )
            db.add(doc)
            await db.flush()
            if dtype != DocumentType.FAQ:
                path = storage_path(org.id, doc.id, doc.file_name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(body, encoding="utf-8")
                doc.storage_path, doc.size_bytes = str(path), len(body.encode())
            doc_ids.append(doc.id)
        await db.commit()
        for did in doc_ids:  # index synchronously so the demo is ready immediately
            await ingest_document(did)
        ai_runs = await _seed_ai_history(org.id, [c.id for c in customers[:12]], now)
        sla = await _seed_operations(org.id, owner.id)
        await _seed_evaluation(org.id, owner.id)
        return {
            "ai_questions_processed": ai_runs,
            "sla_sweep": sla,
            "workspace_id": str(org.id),
            "knowledge_documents": len(doc_ids),
            "customers": len(customers),
            "tickets": ticket_count,
            "conversations": conv_count,
            "login": DEMO_USERS[0][0],
            "password": DEMO_PASSWORD,
        }


async def counts() -> dict:
    async with get_sessionmaker()() as db:
        org = await db.scalar(select(Organization).where(Organization.slug.like(f"{DEMO_SLUG_PREFIX}%")))
        if not org:
            return {"demo": "not seeded"}
        out = {}
        for model in (Customer, Order, Product, Subscription, Ticket, Conversation, Message):
            out[model.__tablename__] = await db.scalar(
                select(func.count()).select_from(model).where(model.organization_id == org.id)
            )
        return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--if-missing", action="store_true", help="Only create the demo workspace if there is none")
    args = parser.parse_args()

    async def run():
        try:
            if args.if_missing:
                async with get_sessionmaker()() as db:
                    if await db.scalar(
                        select(func.count()).select_from(Organization).where(Organization.is_demo.is_(True))
                    ):
                        print("Demo workspace already exists; not reseeding.")
                        return
            print(await (counts() if args.check else seed()))
        finally:
            await dispose_engine()

    asyncio.run(run())


if __name__ == "__main__":
    main()
