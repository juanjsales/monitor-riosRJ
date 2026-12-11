# Pré-avisos silenciosos em Manguinhos

## Comparação com chuva medida

O teste experimental usa Piedade e Grande Méier, com gatilho de 10 mm em 15 min ou 15 mm em 1 h. A variante com maré exige preamar prevista a até duas horas da leitura. A amostra reúne 11 episódios com ocorrência e três janelas chuvosas sem alagamento em Manguinhos nos balanços consultados. Cinco episódios têm gatilho de chuva documentado. Em 25 de janeiro de 2026, o Grande Méier registrou 11,6 mm em 15 min até as 18h, 64 minutos antes da preamar prevista de 19h04. Em 7 de novembro de 2026, a leitura horária das 16h ficou fora da janela de duas horas da preamar de 13h14. [Balanço de janeiro do COR](https://cor.rio/acompanhe-as-ocorrencias-relacionadas-a-chuva-neste-sabado-e-domingo-24-1-e-25-01-na-cidade-do-rio-de-janeiro/) · [Tábua de Ilha Fiscal de 2026](https://de.scribd.com/document/986964641/Tabua-das-Mares-2026)

Os boletins são parciais. A cobertura de séries simultâneas das duas estações segue insuficiente nos controles para estimar falsos alarmes. A antecedência também permanece indeterminada sem horários documentados de início dos alagamentos.

## Previsão arquivada com 24 horas de antecedência

**Resultado** · Nenhum dos quatro episódios avaliados atingiu o limiar na previsão arquivada de 24 horas de antecedência. As quatro janelas tiveram cobertura completa das previsões de 1 h e 3 h para os dez pontos e puderam ser cruzadas com a tábua.

| Episódio | Modelo | Maior previsão de 1 h | Maior previsão de 3 h | Pré-avisos |
|---|---|---:|---:|---:|
| 13–14 jan. 2024 · Avenida Brasil | JMA | 0,9 mm | 2,7 mm | 0 |
| 31 jan. 2024 · Fiocruz | GFS | 0,4 mm | 0,5 mm | 0 |
| 4 fev. 2024 · Fiocruz | GFS | 0,5 mm | 0,7 mm | 0 |
| 9 fev. 2026 · Comunidade de Manguinhos | GFS | 0,5 mm | 1,1 mm | 0 |

Os máximos são o maior valor entre os pontos e horas de cada episódio. O JMA foi usado em 13–14 de janeiro porque a consulta ao arquivo GFS não retornou precipitação válida para esse período. A comparação usa a última previsão no produto de antecedência fixa de 24 horas para cada hora válida. A maré histórica vem da tábua de Ilha Fiscal do CHM, com janela experimental de ±2 h ao redor da preamar.

O Alerta Rio mediu 28,4 mm em 30 min na Ilha do Governador em 31 de janeiro e 30,8 mm em 30 min na Penha em 4 de fevereiro, segundo os relatos das ocorrências. Essas leituras contextualizam a intensidade regional. Elas vêm de estações e janelas diferentes das séries de previsão dos dez pontos. O painel coleta o acumulado medido de 24 h de cinco estações cadastradas no Cemaden. No teste ao vivo, Higienópolis retornou uma leitura válida e as outras quatro estavam sem leitura.

Em **9 de fevereiro de 2026**, o COR registrou alagamento na Rua Leopoldo Bulhões, na altura da Linha Amarela. O Alerta Rio mediu **96,4 mm em Piedade e 86,0 mm no Grande Méier**, das 13h de 9/2 à 1h de 10/2. Às **20h10**, uma reportagem já descrevia transbordamento em Manguinhos. O registro é **39 minutos após** a preamar prevista das **19h31 (0,97 m)** em Ilha Fiscal. Esse intervalo compara a tábua com a hora da publicação. A hora de início da enchente e o tempo de resposta à chuva ainda não foram determinados. [Balanço do COR](https://cor.rio/chuva-no-rio-equipes-da-prefeitura-atuam-em-31-ocorrencias-desde-segunda-9-2-92-ja-foram-finalizadas/) · [Voz das Comunidades](https://vozdascomunidades.com.br/favelas/chuva-forte-castiga-favelas-e-rio-entra-em-estagio-3-acari-mare-e-manguinhos-sofrem-com-transbordamento-de-rios/) · [Reprodução da tábua de Ilha Fiscal de 2026](https://de.scribd.com/document/986964641/Tabua-das-Mares-2026)

Em **7 de novembro de 2026**, o relato de morador registra novo transbordamento após a chuva e descreve a enchente de fevereiro como maior. Das **15h às 16h**, o Alerta Rio mediu **28,4 mm em Piedade e 34,2 mm no Grande Méier**. Essa janela caiu entre a preamar prevista das **13h14 (1,15 m)** e a baixa-mar das **19h59 (0,20 m)**. A hora exata do transbordamento em Manguinhos é desconhecida. O caso foi incluído no replay documental, fora da tabela de desempenho de previsões. Os totais de chuva dos dois episódios têm durações diferentes. [Chuva medida, publicada em O Dia](https://odia.ig.com.br/rio-de-janeiro/2026/11/amp/7320254-temporal-atinge-o-rio.html) · [Balanço do COR](https://cor.rio/municipio-do-rio-de-janeiro-entrou-em-estagio-2-as-15h20-deste-sabado-dia-7-de-novembro-de-2026/) · [Tábua de Ilha Fiscal](https://mymento.com.br/tabua-de-mares/rio-de-janeiro-rj?date=2026-11-07)

As quatro datas são casos positivos conhecidos. As fontes consultadas não informam a hora de início com precisão suficiente para medir a antecedência. A amostra também não estima falsos alarmes nem mostra se a maré melhora a regra, pois o gatilho de chuva ficou abaixo do limiar em todos os casos. O aviso continua restrito ao painel e ao SQLite.

- [13–14 de janeiro · COR](https://cor.rio/municipio-do-rio-entrou-no-estagio-4-as-02h45-deste-domingo-14-01-24/)
- [31 de janeiro · O Dia](https://odia.ig.com.br/rio-de-janeiro/2024/01/6785145-temporal-causa-pontos-de-alagamento-e-complica-volta-para-casa.html)
- [4 de fevereiro · COR](https://cor.rio/municipio-do-rio-entrou-no-estagio-3-as-18h35-deste-domingo-04-02-2024/)
- [Previsões arquivadas · Open-Meteo](https://open-meteo.com/en/docs/previous-runs-api)
- [Tábua histórica · CHM](https://www.marinha.mil.br/chm/sites/www.marinha.mil.br.chm/files/dados_de_mare/41_-_porto_do_rio_de_janeiro_2024_ok.pdf#page=1)
