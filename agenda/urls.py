from django.urls import path

from . import views

app_name = "agenda"

urlpatterns = [
    path("", views.mes, name="mes"),
    path("sincronizar/", views.sincronizar, name="sincronizar"),
    path("nuevo/", views.EventoCreateView.as_view(), name="crear"),
    path("<int:pk>/editar/", views.EventoUpdateView.as_view(), name="editar"),
    path("<int:pk>/borrar/", views.EventoDeleteView.as_view(), name="borrar"),
    path("<int:pk>/hecho/", views.alternar_hecho, name="hecho"),
]
