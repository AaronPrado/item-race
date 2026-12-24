from item_race.limitador import Limitador


class Reloj:
    """Solo avanza cuando alguien duerme."""

    ahora = 0.0

    def __call__(self):
        return self.ahora

    def dormir(self, segundos):
        self.ahora += segundos


def test_cumple_todos_los_limites_sin_esperar_de_mas():
    reloj = Reloj()
    limitador = Limitador((3, 1), (5, 10), reloj=reloj, dormir=reloj.dormir)
    momentos = []
    for _ in range(12):
        limitador.esperar()
        momentos.append(reloj.ahora)
    assert momentos == [0, 0, 0, 1, 1, 10, 10, 10, 11, 11, 20, 20]


def test_no_espera_si_ya_ha_pasado_el_tiempo():
    reloj = Reloj()
    limitador = Limitador((1, 5), reloj=reloj, dormir=reloj.dormir)
    limitador.esperar()
    reloj.ahora = 60
    limitador.esperar()
    assert reloj.ahora == 60
