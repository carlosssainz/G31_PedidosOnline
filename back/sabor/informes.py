"""HU-15 Informe del volumen facturado diariamente.

Criterio: se factura al ENTREGAR. Un pedido cuenta en el día de su entrega
(`fecha_estado` del pedido en estado Entregado). Los cancelados no se facturan;
se informan aparte. Es una consulta: no modifica nada, por eso no genera auditoría.
"""
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP

from . import config as C
from .utilidades import parse_fecha


class ServicioInformes:
    def __init__(self, almacen, reloj):
        self.a = almacen
        self.reloj = reloj

    def facturacion_diaria(self, fecha=None) -> dict:
        f = parse_fecha(fecha) if fecha else self.reloj.ahora().date()
        del_dia = [p for p in self.a.pedidos.values() if p.fecha_estado.date() == f]
        entregados = sorted((p for p in del_dia if p.estado == C.ENTREGADO),
                            key=lambda p: (p.fecha_estado, p.codigo))
        cancelados = [p for p in del_dia if p.estado == C.CANCELADO]

        total = sum((p.total for p in entregados), Decimal("0.00"))
        medio = (total / len(entregados)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) \
            if entregados else Decimal("0.00")

        agrupado = {}   # (tipo, descripción) -> [unidades, importe]
        for p in entregados:
            for l in p.lineas:
                nombre = "Menú diario" if l.tipo == "menu" else l.descripcion
                acc = agrupado.setdefault((l.tipo, nombre), [0, Decimal("0.00")])
                acc[0] += l.cantidad
                acc[1] += l.subtotal
        detalle = [{"tipo": t, "descripcion": n, "unidades": u, "importe": float(i)}
                   for (t, n), (u, i) in sorted(agrupado.items(), key=lambda kv: (-kv[1][1], kv[0][1]))]

        return {"fecha": f.isoformat(),
                "pedidos_entregados": len(entregados),
                "total_facturado": float(total),
                "ticket_medio": float(medio),
                "detalle": detalle,
                "pedidos": [{"codigo": p.codigo,
                             "hora_entrega": p.fecha_estado.isoformat(timespec="seconds"),
                             "cliente": p.cliente, "total": float(p.total)} for p in entregados],
                "pedidos_cancelados": len(cancelados),
                "importe_cancelado": float(sum((p.total for p in cancelados), Decimal("0.00")))}
