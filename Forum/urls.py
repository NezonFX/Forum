"""
URL configuration for Forum project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic import RedirectView
from main.views import home, rate_topic, react_message, topic_create

urlpatterns = [
    path('admin/', admin.site.urls),
    path('accounts/', include('allauth.urls')),
    path('', home, name='home'),
    path('', include('main.urls')),
    path('', include('registr.urls')),
    path('messages/', include('personal_messages.urls')),
    path('message/', RedirectView.as_view(pattern_name='chat_list', permanent=False)),
    path('topics/create/', topic_create, name='topic-create'),
    path('rate/<int:topic_id>/', rate_topic, name='rate_topic'),
    path('react/<int:topic_id>/', react_message, name='react_message'),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)