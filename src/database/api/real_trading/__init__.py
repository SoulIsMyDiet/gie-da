"""Moduł rzeczywistego handlu: filtry, propozycje, zlecenia i realizacje IBKR.

Moduł działa niezależnie od symulacji transakcji: tylko odczytuje tabele
``signals`` i ``transactions`` oraz zapisuje własne tabele ``real_trade_*``.
"""
