# NOEL – bufor (tylko odczyt) v0.1.0

Nieoficjalna aplikacja dla Home Assistant OS. Odczytuje widoczny schemat portalu https://noel.mybero.com we własnej przeglądarce działającej w osobnym kontenerze HA. Nie jest potrzebny ChatGPT, lokalne hasło centralki ani udostępnianie HA przez Internet. Nie zmienia temperatur zadanych, ustawień grzałki ani pomp. Nie ma przycisków, przełączników ani tematów poleceń MQTT.

## Instalacja
1. W HA zainstaluj oficjalną aplikację **Mosquitto broker** i uruchom ją, jeżeli jeszcze nie masz brokera. Dodaj integrację MQTT (Ustawienia → Urządzenia i usługi), jeśli nie jest skonfigurowana.
2. Ustawienia → Aplikacje (dawniej Dodatki) → Zainstaluj aplikację → menu ⋮ → Repozytoria. Dodaj https://github.com/cwtai402/noel-ha-readonly. To repozytorium aplikacji, nie Marketplace/HACS.
3. Zainstaluj **NOEL – bufor (tylko odczyt)**. Pierwsze budowanie obrazu Chromium może potrwać kilka minut i wymaga miejsca na dysku.
4. W zakładce Konfiguracja wpisz adres e-mail konta obserwatora NOEL i hasło. Domyślne pola pokojowe 85 i 86 odpowiadają wariantowi schematu z CO1/CO2; można je zmienić, jeżeli model ma inne identyfikatory. Pole device_id jest opcjonalne: pozostaw puste dla konta z jednym buforem. Jeżeli wybierasz konkretny bufor wpisz numer widoczny przy jego nazwie w portalu. Aplikacja nie przełącza urządzeń automatycznie.
5. Zapisz, uruchom aplikację, sprawdź Dziennik oraz Ustawienia → Urządzenia i usługi → MQTT → NOEL Bufor. Porównaj wszystkie pomiary z portalem, zwłaszcza przypisanie obu pokoi.
6. Jeśli pomiary są poprawne, włącz Uruchom przy starcie. HA będzie zapisywać historię od chwili uruchomienia. Nie są importowane wstecznie pomiary historyczne.

## Sensory
3 temperatury bufora (góra, środek, dół); temperatura zewnętrzna; temperatury zasilania CO1 i CO2; temperatury i wilgotności dwóch czujników pokojowych; zadane temperatury pokojowe i pozycje zaworów. Rejestry nieobecne lub błędne są nieznane, nie zastępujemy ich zerem. Nie publikujemy liczników energii ani mocy, bo nie są pomiarem rzeczywistego poboru bez potwierdzenia. Odczyt domyślnie co 120 sekund, wyłącznie w HA.

## Bezpieczeństwo i ograniczenia
- Logowanie wyłącznie do domeny noel.mybero.com poprzez HTTPS z weryfikacją TLS. Konto tylko do odczytu. Aplikacja działa we własnym, nieuprzywilejowanym kontenerze. Nie udostępnia portu ani katalogów HA. Hasło wpisujesz w ustawieniach aplikacji; HA przechowuje konfigurację lokalnie.
- Zasoby przeglądarki z innych domen są blokowane; podczas odczytu nie są klikane żadne elementy sterowania. MQTT automatycznie korzysta z lokalnej usługi Supervisor.
- Jeśli odczyt nie jest potwierdzony lub sesja przestaje działać, nie wyświetlamy fałszywych zer. Brak wiadomości przez limit czasu oznacza niedostępność. Portal może sam wyświetlać ostatnio znaną wartość: czas pobrania nie jest czasem próbki sterownika. Nie używać do bezpieczeństwa kotłowni lub automatycznego sterowania.
- Wersja pilotażowa. Sprawdzono nazwy i jednostki czujników na działającym portalu i testy parsera. Nie potwierdzono jeszcze budowy kontenera na HA OS ani połączenia aplikacji z żywym kontem przez HA. W razie problemu wyłącz aplikację i zgłoś błąd po usunięciu z logów informacji prywatnych. Nie udostępniaj hasła.

Dokumentacja: [aplikacje HA](https://contributors.home-assistant.io/apps/guides/repository/), [MQTT discovery](https://www.home-assistant.io/integrations/mqtt/), [usługi Supervisor](https://contributors.home-assistant.io/apps/supervisor-api/services/).
