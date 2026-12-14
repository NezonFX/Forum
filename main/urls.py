from django.urls import path
from django.views.generic import RedirectView
from . import views

urlpatterns = [
    path("topic/create/", views.topic_create, name="topic-create"),
    path("rate/<int:topic_id>/", views.rate_topic, name="rate-topic"),
    path("react/<int:topic_id>/", views.react_message, name="react-message"),
    path("message/", RedirectView.as_view(pattern_name="chat_list", permanent=False)),
    path("", views.home_view, name="home"),
]