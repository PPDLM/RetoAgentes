# Presidencia 2024 · Jalisco, sección 0024, casilla básica 1

El simulador usa el cómputo de esta casilla y conserva los identificadores públicos de Unity. Tellez confirmó la asignación A = Gálvez, B = Máynez y C = Sheinbaum.

## La fila oficial

Elección federal de Presidencia de la República, 2 de junio de 2024. Jalisco (14), distrito federal 01 con cabecera en Tequila, sección 0024, básica número 1 (B1). Clave de casilla `140024B0100`, clave de acta `140024B01002`. El INE clasifica el resultado como recuento. [Ver la tabla del INE para la casilla](https://computos2024.ine.mx/presidencia/nacional/entidad/14/distrito/1/seccion/24/casilla/0) · [Datos que alimentan la tabla, sección 24](https://computos2024.ine.mx/assets/JSON/PRESIDENTE/DISTRITAL/ActasJSON_14_1.json)

En la descarga del INE del 8 de junio a las 20:30, abrir `20240608_2030_COMPUTOS_PRES.zip` y filtrar `PRES_2024.csv` por la clave de casilla. El separador es la barra vertical (`|`). El catálogo adjunto `PRES_CANDIDATURAS_2024.csv` identifica la candidatura de cada columna. Cada voto con marcas para dos o tres partidos de la misma coalición se cuenta una sola vez para su candidatura. [Descargar la base oficial de cómputos](https://computos2024.ine.mx/20240608_2030_COMPUTOS.zip)

| Candidatura | Partido o coalición | Columnas y votos de la fila del INE | Suma |
|---|---|---|---:|
| Bertha Xóchitl Gálvez Ruiz | Fuerza y Corazón por México | PAN 36, PRI 66, PRD 2, PAN-PRI-PRD 9, PAN-PRI 0, PAN-PRD 0, PRI-PRD 0 | 113 |
| Jorge Álvarez Máynez | Movimiento Ciudadano | MC 105 | 105 |
| Claudia Sheinbaum Pardo | Sigamos Haciendo Historia | PVEM 15, PT 18, Morena 157, PVEM-PT-Morena 8, PVEM-PT 1, PVEM-Morena 0, PT-Morena 3 | 202 |

Los rubros cuadran con el total del INE. Las tres candidaturas suman **420** votos. Con **5 nulos** y **0 por candidaturas no registradas**, se llega a **425 emitidos**. La lista nominal es de **596** y la participación es 425 / 596 = **71.3087 %**.

## Qué se sabe de A, B y C

La prueba estatal original enumera los conteos en orden A, B y C, sin nombres ni fuente. El PR de Pepe dejó pendiente la identificación. Para esta calibración se usa la asignación confirmada por Tellez y el catálogo del INE identifica las candidaturas que reciben los votos de cada columna. [Prueba estatal](test_personalidades.py) · [PR de Pepe](https://github.com/PPDLM/RetoAgentes/pull/1) · [Guía de integración](https://docs.google.com/document/d/1rJQhMbbJCfmYFC2onHVUgWJIy1DiqszNQMQERi_lZbE/edit)

| Rubro | Referencia provisional del código | PREP de Jalisco (3 de junio) | Cómputos distritales de Jalisco (8 de junio) |
|---|---:|---:|---:|
| A en el código / Gálvez en el INE¹ | 1 357 385 | 1 305 325 | 1 384 825 |
| B en el código / Máynez en el INE¹ | 657 745 | 629 966 | 670 462 |
| C en el código / Sheinbaum en el INE¹ | 1 688 243 | 1 595 010 | 1 720 921 |
| Nulos | 91 785 | 83 154 | 87 479 |
| Candidaturas no registradas | 3 098 | 7 862 | 8 652 |
| Total emitido | 3 798 256 | 3 621 317 | 3 872 339 |

¹ Las filas comparan las letras del código con los nombres elegidos para la calibración actual. Ninguno de los tres conteos del código coincide con un total por candidatura de estas publicaciones. Para el PREP se sumaron las actas de Jalisco con `CONTABILIZADA = 1`. Para los cómputos se sumaron los registros de Jalisco con resultado numérico, incluidas las modalidades especiales. Cinco filas del cómputo figuran como paquete no recibido. Ambas sumas agrupan las columnas según el catálogo de la publicación correspondiente. La fuente exacta de la referencia provisional sigue pendiente. [PREP oficial, corte del 3 de junio a las 20:05](https://prep2024.ine.mx/publicacion/nacional/assets/20240603_2005_PREP.zip) · [Cómputos oficiales, corte del 8 de junio a las 20:30](https://computos2024.ine.mx/20240608_2030_COMPUTOS.zip)

## Calibración activa

Los porcentajes objetivo se calculan sobre los votos de las tres candidaturas. El porcentaje esperado se obtiene al multiplicar los pesos de los cuatro perfiles por la matriz de preferencias del proyecto. Ambos porcentajes son condicionales a que el voto sea por una de las tres candidaturas. Una jornada simulada realiza sorteos y sus conteos pueden variar.

| Identificador público | Candidatura confirmada | Objetivo estatal anterior | Votos de la casilla | Objetivo de la casilla | Modelo esperado |
|---|---|---:|---:|---:|---:|
| Candidato A | Bertha Xóchitl Gálvez Ruiz | 36.6527 % | 113 | 26.9048 % | 26.9048 % |
| Candidato B | Jorge Álvarez Máynez | 17.7607 % | 105 | 25.0000 % | 25.0000 % |
| Candidato C | Claudia Sheinbaum Pardo | 45.5866 % | 202 | 48.0952 % | 48.0952 % |

El denominador anterior es 3 703 373 y el de la casilla es 420. El calibrador encuentra una solución exacta con el mínimo de 1 % por perfil y la matriz existente. La norma del error en proporciones es 1.36 × 10⁻¹⁶ por redondeo numérico. Los votos nulos se sortean antes de elegir candidatura. Su probabilidad usa los **425 emitidos** como denominador. Los votos por candidaturas no registradas se conservan como rubro documental.

| Parámetro | Referencia estatal anterior | Casilla 0024 B1 |
|---|---:|---:|
| Perfil 0 | 48.926354 % | 47.092902 % |
| Perfil 1 | 14.738006 % | 25.442192 % |
| Perfil 2 | 1.000000 % | 11.243039 % |
| Perfil 3 | 35.335640 % | 16.221868 % |
| Voto nulo | 2.416500 % | 1.176471 % (5 / 425) |

El resultado se puede reproducir desde este directorio con las dependencias de `requirements.txt`.

```bash
python calibrar_personalidades.py 113 105 202 5 --no-registrados 0
```

La base integrada es `main` en `af2df38`. Contiene `tellez` (`3d3d91e`) a través de `pepe/funcionario` (`8548cb4`) y la integración de terremoto. En esa base pasaron 42 pruebas y 27 subpruebas. El endpoint `/init` usa los 425 votos emitidos como número predeterminado de votantes. Una simulación puede registrar menos depósitos por abandonos o rechazos.

La prueba de calibración activa compara los pesos y la tasa de nulos con el resultado del calibrador para la casilla. Los conteos estatales siguen ejercitando los límites del calibrador. La prueba de respaldo usa un ejemplo con datos ausentes. La prueba HTTP de robo fija los 15 votantes de su escenario original, porque con 425 cambia la secuencia de la jornada aun usando la misma semilla 201. El escenario de 15 conserva la expectativa de un robo de una boleta en el minuto 24 y comprueba el mismo evento al reintentar.
