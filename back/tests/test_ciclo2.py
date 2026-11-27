"""Ciclo 2: HU-12 modificar pedido, HU-13 cancelar pedido, HU-15 informe de facturación."""
import sys, os, unittest
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sabor import api
from sabor.sistema import Sistema
from sabor.datos_iniciales import cargar
from sabor.errores import ErrorNegocio
from sabor.auditoria import fijar_actor


class RelojFalso:
    def __init__(self): self.t = datetime(2026, 11, 7, 13, 0)
    def ahora(self): return self.t
    def avanzar(self, **kw): self.t += timedelta(**kw)


class TestCiclo2(unittest.TestCase):
    def setUp(self):
        fijar_actor(None)
        self.reloj = RelojFalso()
        self.s = Sistema(self.reloj)
        cargar(self.s)
        self.cod = {p.nombre: p.codigo for p in self.s.almacen.platos.values()}

    def cliente(self, login="ana"):
        s = self.s
        s.usuarios.registrar_cliente("Ana Pérez", "C/ Mayor 1", f"{login}@mail.com", login, "secreto1")
        s.usuarios.activar_cuenta(s.almacen.bandeja_correos[-1]["enlace"].split("=")[1])
        return s.usuarios.autenticar(s.usuarios.login(login, "secreto1")["token"])

    def plato(self, nombre, n=1):
        return {"tipo": "plato", "id": self.cod[nombre], "cantidad": n}

    def entregar(self, codigo):
        self.s.pedidos.actualizar_estado(codigo, "En preparación")
        self.s.pedidos.actualizar_estado(codigo, "Entregado")

    # ---------------- HU-12 ----------------
    def test_modificar_en_plazo(self):
        s = self.s
        ana = self.cliente()
        ped = s.pedidos.confirmar(ana, [self.plato("Samosa", 3)])
        self.assertEqual(ped["total"], 13.5)
        self.reloj.avanzar(minutes=4)
        m = s.pedidos.modificar(ana, ped["codigo"],
                                [self.plato("Samosa", 1), self.plato("Lassi de mango", 2)], "C/ Nueva 5")
        self.assertEqual((m["total"], m["direccion"], m["estado"]), (10.5, "C/ Nueva 5", "Recibido"))
        self.assertEqual(len(m["lineas"]), 2)
        self.assertEqual(m["tiempo_restante_segundos"], 360)      # el plazo no se reinicia
        self.assertEqual(s.pedidos.mis_pedidos(ana)[0]["total"], 10.5)
        self.assertEqual(s.pedidos.pedidos_entrantes()[0]["productos"], ["1 x Samosa", "2 x Lassi de mango"])
        m = s.pedidos.modificar(ana, ped["codigo"], direccion="C/ Otra 9")   # solo la dirección
        self.assertEqual((m["total"], m["direccion"]), (10.5, "C/ Otra 9"))

    def test_modificar_invalido_no_altera_el_pedido(self):
        s = self.s
        ana = self.cliente()
        ped = s.pedidos.confirmar(ana, [self.plato("Samosa", 3)])
        malos = [dict(items=[self.plato("Chatamari")]),            # solo en almacén, no en carta
                 dict(items=[]),
                 dict(items=[self.plato("Samosa", 0)]),
                 dict(direccion="   "),
                 dict()]                                           # nada que modificar
        for kw in malos:
            with self.assertRaises(ErrorNegocio): s.pedidos.modificar(ana, ped["codigo"], **kw)
        # una dirección válida con items inválidos tampoco cambia nada (atómico)
        with self.assertRaises(ErrorNegocio):
            s.pedidos.modificar(ana, ped["codigo"], [self.plato("Chatamari")], "C/ Nueva 5")
        mio = s.pedidos.mis_pedidos(ana)[0]
        self.assertEqual((mio["total"], mio["direccion"], len(mio["lineas"])), (13.5, "C/ Mayor 1", 1))

    def test_modificar_y_cancelar_pedido_ajeno(self):
        s = self.s
        ana, bea = self.cliente("ana"), self.cliente("bea")
        ped = s.pedidos.confirmar(ana, [self.plato("Samosa")])
        for fn in (lambda: s.pedidos.modificar(bea, ped["codigo"], direccion="X 1"),
                   lambda: s.pedidos.cancelar(bea, ped["codigo"]),
                   lambda: s.pedidos.cancelar(bea, "PED-99999")):
            with self.assertRaises(ErrorNegocio) as e: fn()
            self.assertEqual(e.exception.estado, 404)
        self.assertEqual(s.pedidos.mis_pedidos(ana)[0]["estado"], "Recibido")

    # ---------------- regla de los 10 minutos (HU-12 y HU-13) ----------------
    def test_plazo_de_10_minutos(self):
        s = self.s
        ana = self.cliente()
        ped = s.pedidos.confirmar(ana, [self.plato("Samosa")])
        self.reloj.avanzar(minutes=9, seconds=59)
        s.pedidos.modificar(ana, ped["codigo"], direccion="C/ A 1")   # aún en plazo
        self.reloj.avanzar(seconds=2)                                 # 10 min 1 s
        for fn in (lambda: s.pedidos.modificar(ana, ped["codigo"], direccion="C/ B 2"),
                   lambda: s.pedidos.cancelar(ana, ped["codigo"])):
            with self.assertRaises(ErrorNegocio) as e: fn()
            self.assertEqual(e.exception.estado, 409)
        mio = s.pedidos.mis_pedidos(ana)[0]
        self.assertEqual((mio["estado"], mio["modificable"], mio["direccion"]), ("Recibido", False, "C/ A 1"))

    def test_en_preparacion_ya_no_se_puede_tocar(self):
        s = self.s
        ana = self.cliente()
        ped = s.pedidos.confirmar(ana, [self.plato("Samosa")])
        self.reloj.avanzar(minutes=2)                                  # aún dentro del plazo
        s.pedidos.actualizar_estado(ped["codigo"], "En preparación")
        for fn in (lambda: s.pedidos.modificar(ana, ped["codigo"], direccion="C/ B 2"),
                   lambda: s.pedidos.cancelar(ana, ped["codigo"])):
            with self.assertRaises(ErrorNegocio) as e: fn()
            self.assertEqual(e.exception.estado, 409)

    # ---------------- HU-13 ----------------
    def test_cancelar(self):
        s = self.s
        ana = self.cliente()
        ped = s.pedidos.confirmar(ana, [self.plato("Samosa")])
        self.reloj.avanzar(minutes=3)
        c = s.pedidos.cancelar(ana, ped["codigo"])
        self.assertEqual((c["estado"], c["modificable"], c["tiempo_restante_segundos"]),
                         ("Cancelado", False, 0))
        self.assertEqual(s.pedidos.mis_pedidos(ana)[0]["estado"], "Cancelado")   # sigue en el histórico
        self.assertIn(ped["codigo"], s.almacen.pedidos)
        self.assertEqual(s.pedidos.pedidos_entrantes(), [])                       # cocina no lo ve
        for fn in (lambda: s.pedidos.cancelar(ana, ped["codigo"]),
                   lambda: s.pedidos.modificar(ana, ped["codigo"], direccion="C/ B 2"),
                   lambda: s.pedidos.actualizar_estado(ped["codigo"], "En preparación")):
            with self.assertRaises(ErrorNegocio) as e: fn()
            self.assertEqual(e.exception.estado, 409)

    # ---------------- HU-15 ----------------
    def test_informe_facturacion(self):
        s, c = self.s, self.cod
        hoy = self.reloj.ahora().date().isoformat()
        s.menu.configurar_menu(hoy,
            [{"codigo": c["Samosa"]}, {"codigo": c["Pakora"]}, {"codigo": c["Ensalada Sadheko"]}],
            [{"codigo": c["Pollo Tandoori"]}, {"codigo": c["Dal Bhat"]}, {"codigo": c["Curry de Verduras"]}],
            [{"codigo": c["Kheer"]}, {"codigo": c["Gulab Jamun"]}])
        ana, bea = self.cliente("ana"), self.cliente("bea")
        menu = {"tipo": "menu", "fecha": hoy, "cantidad": 2,
                "opciones": {"entrante": c["Samosa"], "principal": c["Dal Bhat"], "postre": c["Kheer"]}}
        a = s.pedidos.confirmar(ana, [menu, self.plato("Lassi de mango")])            # 33.00 entregado
        b = s.pedidos.confirmar(bea, [self.plato("Samosa", 2), self.plato("Pakora")])  # 13.20 entregado
        x = s.pedidos.confirmar(ana, [self.plato("Pollo Tandoori")])                   # 11.50 cancelado
        s.pedidos.confirmar(bea, [self.plato("Samosa")])                               # 4.50 sigue Recibido
        s.pedidos.cancelar(ana, x["codigo"])
        self.entregar(a["codigo"]); self.entregar(b["codigo"])

        r = s.informes.facturacion_diaria(hoy)
        self.assertEqual((r["fecha"], r["pedidos_entregados"], r["total_facturado"], r["ticket_medio"]),
                         (hoy, 2, 46.2, 23.1))
        self.assertEqual([(d["tipo"], d["descripcion"], d["unidades"], d["importe"]) for d in r["detalle"]],
                         [("menu", "Menú diario", 2, 30.0), ("plato", "Samosa", 2, 9.0),
                          ("plato", "Pakora", 1, 4.2), ("plato", "Lassi de mango", 1, 3.0)])
        self.assertEqual([p["codigo"] for p in r["pedidos"]], [a["codigo"], b["codigo"]])
        self.assertEqual((r["pedidos_cancelados"], r["importe_cancelado"]), (1, 11.5))
        self.assertEqual(s.informes.facturacion_diaria(), r)                           # por defecto, hoy

        vacio = s.informes.facturacion_diaria("2026-11-06")                            # día sin pedidos
        self.assertEqual((vacio["pedidos_entregados"], vacio["total_facturado"], vacio["ticket_medio"],
                          vacio["detalle"], vacio["pedidos"]), (0, 0.0, 0.0, [], []))
        with self.assertRaises(ErrorNegocio): s.informes.facturacion_diaria("7/11/2026")

    def test_se_factura_el_dia_de_la_entrega(self):
        s = self.s
        self.reloj.t = datetime(2026, 11, 7, 23, 50)
        ana = self.cliente()
        ped = s.pedidos.confirmar(ana, [self.plato("Samosa", 2)])
        s.pedidos.actualizar_estado(ped["codigo"], "En preparación")
        self.reloj.avanzar(minutes=35)                                                 # 00:25 del día 8
        s.pedidos.actualizar_estado(ped["codigo"], "Entregado")
        self.assertEqual(s.informes.facturacion_diaria("2026-11-07")["pedidos_entregados"], 0)
        r = s.informes.facturacion_diaria("2026-11-08")
        self.assertEqual((r["pedidos_entregados"], r["total_facturado"]), (1, 9.0))

    # ---------------- permisos en la API ----------------
    def test_api_permisos(self):
        s = self.s
        self.cliente()
        tok = lambda u, pw: s.usuarios.login(u, pw)["token"]
        tana, admin, chef, personal = (tok("ana", "secreto1"), tok("admin", "admin123"),
                                       tok("chef", "chef123"), tok("personal", "personal123"))

        def llamar(m, p, token, body=None, q=None):
            for mm, pat, f in api.RUTAS:
                r = pat.fullmatch(p)
                if mm == m and r:
                    return f(s, token, r.groupdict(), q or {}, body or {})
            self.fail(f"ruta no encontrada: {m} {p}")

        cod = llamar("POST", "/pedidos", tana, {"items": [self.plato("Samosa", 2)]})["codigo"]
        for otro in (chef, admin, personal):
            for m, body in (("PUT", {"direccion": "X 1"}), ("DELETE", None)):
                with self.assertRaises(ErrorNegocio) as e: llamar(m, f"/pedidos/{cod}", otro, body)
                self.assertEqual(e.exception.estado, 403, (m, otro))
        with self.assertRaises(ErrorNegocio) as e: llamar("PUT", f"/pedidos/{cod}", None, {"direccion": "X 1"})
        self.assertEqual(e.exception.estado, 401)
        self.assertEqual(llamar("PUT", f"/pedidos/{cod}", tana, {"direccion": "X 1"})["direccion"], "X 1")
        self.assertEqual(llamar("DELETE", f"/pedidos/{cod}", tana)["estado"], "Cancelado")
        # el informe es solo del administrador
        for otro in (tana, chef, personal):
            with self.assertRaises(ErrorNegocio) as e: llamar("GET", "/admin/facturacion", otro)
            self.assertEqual(e.exception.estado, 403)
        with self.assertRaises(ErrorNegocio) as e: llamar("GET", "/admin/facturacion", None)
        self.assertEqual(e.exception.estado, 401)
        r = llamar("GET", "/admin/facturacion", admin, q={"fecha": "2026-11-07"})
        self.assertEqual((r["pedidos_entregados"], r["pedidos_cancelados"]), (0, 1))
        with self.assertRaises(ErrorNegocio) as e: llamar("GET", "/admin/facturacion", admin, q={"fecha": "mal"})
        self.assertEqual(e.exception.estado, 400)

    # ---------------- auditoría ----------------
    def test_auditoria_ciclo2(self):
        s = self.s
        ev = s.auditoria.eventos
        ana = self.cliente()
        ped = s.pedidos.confirmar(ana, [self.plato("Samosa", 3)])
        s.pedidos.modificar(ana, ped["codigo"], [self.plato("Samosa", 1), self.plato("Lassi de mango", 2)])
        e = ev[-1]
        self.assertEqual((e["accion"], e["actor"], e["id"]), ("PEDIDO_MODIFICADO", "ana", ped["codigo"]))
        self.assertEqual(e["detalle"]["cambios"]["total"], {"antes": 13.5, "despues": 10.5})
        n = len(ev)
        s.pedidos.modificar(ana, ped["codigo"], direccion="C/ Mayor 1")   # sin cambio real: sin evento
        self.assertEqual(len(ev), n)
        self.reloj.avanzar(minutes=11)
        with self.assertRaises(ErrorNegocio): s.pedidos.cancelar(ana, ped["codigo"])   # rechazado: sin evento
        self.assertEqual(len(ev), n)
        ped2 = s.pedidos.confirmar(ana, [self.plato("Pakora")])
        s.pedidos.cancelar(ana, ped2["codigo"])
        e = ev[-1]
        self.assertEqual((e["accion"], e["actor"], e["id"]), ("PEDIDO_CANCELADO", "ana", ped2["codigo"]))
        self.assertEqual(e["detalle"], {"estado_anterior": "Recibido", "total": 4.2})


if __name__ == "__main__":
    unittest.main()
