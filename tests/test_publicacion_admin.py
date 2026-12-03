import io
from datetime import timedelta

from app.extensions import db
from app.models import DatasetRegistro, Foto, Propiedad, Usuario, Visita
from app.utils import ahora_lima
from .conftest import cliente_con_rol, datos_publicacion, png_bytes, publicar


def test_admin_publica_directamente_y_atiende_sus_contactos(app, client):
    admin = cliente_con_rol(app, "administrador")
    comprador = cliente_con_rol(app, "comprador")
    otro_admin = cliente_con_rol(app, "administrador", "otro@test.pe")
    form = admin.get("/admin/publicaciones/nueva")
    assert form.status_code == 200 and b'Publicar en el cat' in form.data
    datos = datos_publicacion()
    datos["fotos"] = (io.BytesIO(png_bytes()), "vivienda.png")
    # Los campos sensibles enviados por el cliente no eligen propietario.
    datos["vendedor_id"] = "999999"
    respuesta = admin.post("/admin/publicaciones/nueva", data=datos, content_type="multipart/form-data")
    assert respuesta.status_code == 302
    with app.app_context():
        p = Propiedad.query.one()
        pid = p.id
        assert p.estado == "aprobada" and len(p.fotos) == 1
        assert p.vendedor.email == "administrador@test.pe"
        assert DatasetRegistro.query.count() == 0
        uid = Usuario.query.filter_by(rol="comprador").one().id
        visita = Visita(propiedad_id=pid, comprador_id=uid, fecha_hora=ahora_lima() + timedelta(days=1), modalidad="presencial")
        db.session.add(visita)
        db.session.commit()
        vid = visita.id
    assert "Departamento moderno" in client.get("/propiedades").get_data(as_text=True)
    detalle = admin.get(respuesta.headers["Location"])
    assert detalle.status_code == 200
    assert f"/admin/publicaciones/{pid}/editar" in detalle.get_data(as_text=True)
    contacto = comprador.post(f"/propiedades/{pid}/contactar", data={"contenido": "Me interesa conocer esta vivienda"})
    conversacion = contacto.headers["Location"]
    assert admin.get(conversacion).status_code == 200
    assert admin.post(conversacion, data={"contenido": "Coordinemos una visita"}).status_code == 302
    assert otro_admin.get(conversacion).status_code == 403
    assert admin.get("/mensajes").status_code == 200
    assert "Solicitudes recibidas" in admin.get("/visitas").get_data(as_text=True)
    assert otro_admin.post(f"/visitas/{vid}/responder", data={"accion": "confirmar"}).status_code == 403
    assert admin.post(f"/visitas/{vid}/responder", data={"accion": "confirmar"}).status_code == 302
    assert admin.get(f"/admin/publicaciones/{pid}/editar").status_code == 200


def test_permisos_fotos_y_moderacion_no_se_omiten(app, client):
    admin = cliente_con_rol(app, "administrador")
    assert client.get("/admin/publicaciones/nueva").status_code == 302
    for rol in ("comprador", "vendedor"):
        c = cliente_con_rol(app, rol)
        assert c.get("/admin/publicaciones/nueva").status_code == 403
        assert c.post("/admin/publicaciones/nueva", data=datos_publicacion()).status_code == 403
    assert admin.post("/admin/publicaciones/nueva", data=datos_publicacion()).status_code == 422
    datos = datos_publicacion()
    datos["fotos"] = (io.BytesIO(b"no es una imagen"), "falsa.png")
    assert admin.post("/admin/publicaciones/nueva", data=datos, content_type="multipart/form-data").status_code == 422
    with app.app_context():
        assert Propiedad.query.count() == 0
    vendedor = app.test_client()
    vendedor.post("/login", data={"email": "vendedor@test.pe", "password": "Clave12345"})
    assert publicar(vendedor, estado="aprobada", admin="1").status_code == 302
    with app.app_context():
        assert Propiedad.query.one().estado == "pendiente"


def test_admin_quita_portada_local_faltante_desde_edicion(app, client):
    vendedor = cliente_con_rol(app, "vendedor")
    otro_vendedor = cliente_con_rol(app, "vendedor", "otro-vendedor@test.pe")
    admin = cliente_con_rol(app, "administrador")
    assert publicar(vendedor).status_code == 302
    url_nueva = "https://res.cloudinary.com/demo/image/upload/casa.jpg"
    with app.app_context():
        propiedad = Propiedad.query.one()
        propiedad.estado = "aprobada"
        portada = propiedad.fotos[0]
        portada.archivo = "portada-faltante.jpg"
        nueva = Foto(archivo="", orden=1, cloudinary_secure_url=url_nueva, cloudinary_public_id="casa")
        propiedad.fotos.append(nueva)
        db.session.commit()
        propiedad_id, portada_id, nueva_id = propiedad.id, portada.id, nueva.id

    editar = f"/admin/publicaciones/{propiedad_id}/editar"
    quitar_portada = f"/vendedor/fotos/{portada_id}/eliminar"
    assert quitar_portada in admin.get(editar).get_data(as_text=True)
    assert otro_vendedor.post(quitar_portada).status_code == 403
    respuesta = admin.post(quitar_portada)
    assert respuesta.status_code == 302 and respuesta.headers["Location"] == editar
    assert admin.post(f"/vendedor/fotos/{nueva_id}/eliminar").status_code == 302
    assert f'src="{url_nueva}"' in client.get("/propiedades").get_data(as_text=True)
    with app.app_context():
        propiedad = db.session.get(Propiedad, propiedad_id)
        assert propiedad.estado == "aprobada"
        assert [foto.id for foto in propiedad.fotos] == [nueva_id]
