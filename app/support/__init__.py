"""Support-kit: стандартный приём обращений в поддержку для продуктов студии.

Состав:
- schemas.py   — что присылает виджет и что уходит в хаб (контракт ticket-schema 1.0);
- forwarder.py — доставка обращения в хаб поддержки;
- ratelimit.py — ограничение частоты обращений с одного адреса;
- router.py    — эндпоинты POST /support/tickets и GET /support/widget.js;
- static/widget.js — кнопка и форма обращения с автосбором контекста.

Подключение продукта — docs/SUPPORT.md.
"""
