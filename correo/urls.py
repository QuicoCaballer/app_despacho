from django.urls import path

from . import views

app_name = "correo"

urlpatterns = [
    path("", views.bandeja, name="bandeja"),
    path("cuenta/", views.conectar, name="conectar"),
    path("cuenta/iniciar/", views.iniciar_oauth, name="iniciar_oauth"),
    path("cuenta/desconectar/", views.desconectar, name="desconectar"),
    path("cuenta/calendario/", views.calendario_alternar, name="calendario_alternar"),
    path("oauth/callback/", views.oauth_callback, name="oauth_callback"),
    path("redactar/", views.redactar, name="redactar"),
    path("mensaje/<slug:msg_id>/", views.mensaje, name="mensaje"),
    path("mensaje/<slug:msg_id>/vincular/", views.vincular, name="vincular"),
    path("mensaje/<slug:msg_id>/responder/", views.responder, name="responder"),
]
