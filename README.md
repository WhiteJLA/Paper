# Lotería Polymarket — paper trading

Simulación con **$200 de mentira**. No usa cuentas, keys ni wallets: solo lee datos públicos de Polymarket.

**Regla:** órdenes de compra a 0,5¢ en el lado "Sí" de mercados de política/IA/economía que hoy valen ≤5¢.
Al llenarse, vende la mitad a 5¢ y mantiene la otra mitad hasta la resolución.

- Corre solo cada 15 min con GitHub Actions (`.github/workflows/loteria.yml`).
- Cómo va: **[REPORTE.md](REPORTE.md)** · Detalle: `loteria_trades.csv`
- Correrlo a mano: pestaña **Actions → Loteria paper trading → Run workflow**.
- Reiniciar desde cero: borra `loteria_estado.json` y `loteria_trades.csv` del repo.
