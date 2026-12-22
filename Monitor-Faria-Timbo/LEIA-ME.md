# Monitor Faria–Timbó

No Windows, abra **INICIAR.cmd** e mantenha a janela do coletor aberta. O endereço é http://127.0.0.1:8765. Também é possível iniciar em um terminal com `python monitor.py`. Use Python 3.10 ou superior. A aplicação usa a biblioteca padrão e escuta somente no próprio computador.

O painel abre na aba **Agora** quando iniciado em modo conectado (e no **Replay** com `--offline`). Na aba **Agora**, o coletor consulta em tempo real:

- **Sistema Alerta Rio** (`mc.json` e `SituacaoAtual.html`): acumulados de `5 min`, `10 min`, `15 min`, `1 h`, `4 h`, `24 h` e `96 h` nas estações da bacia e entorno (Piedade, Grande Méier, Madureira, Irajá, Penha, Ilha do Governador, São Cristóvão, Grajaú e Tijuca/Muda), classificação oficial de intensidade horária e probabilidade de escorregamento na Baía de Guanabara.
- **COR Rio** (`appcor.cor-rio.work/estagio_cidade`): estágio operacional vigente da cidade (1 a 5).
- **Cemaden** (`311_24.json`): acumulados medidos de `24 h` em cinco estações próximas (Higienópolis, Pilares, Abolição, Vicente de Carvalho e Penha).

Quando o Alerta Rio fica sem medições recentes, o topo identifica **Cemaden (reserva)** e informa a maior leitura disponível entre essas estações. O painel prioriza os dados de 1 hora do Mapa Interativo e usa o acumulado de 24 horas quando as leituras horárias faltam. Exibe a estação e o horário da leitura horária ou da publicação diária. A reserva mantém a observação de chuva visível. A estimativa de cheia principal usa as medições do Alerta Rio. Sem elas, o painel pode mostrar, separada e rotulada como previsão, uma **estimativa de risco de cheia pela chuva prevista** do Open-Meteo (GFS), por até 3 h após a coleta. O bloco some 1 h depois do pico previsto. Ela não dispara alertas nem notificações e não altera o nível de risco, e a reserva do Cemaden não a substitui.

O coletor também consulta o Cemaden a cada 10 minutos enquanto o Alerta Rio funciona. Arquiva as horas concluídas no SQLite e, em **Avaliação histórica**, mostra quantas horas UTC têm leitura de 1 h nas duas redes, inclusive nos episódios e controles cadastrados. O cruzamento mede cobertura. Os acumulados de 24 horas ficam fora dessa comparação.
- **Maré contínua de Ilha Fiscal** (`mares.json`, com extensão para **2027**): interpolação cossenoidal entre extremos da tábua astronômica (`enchente`, `vazante`, `estofo`) e janela de 24 h.
- **Vento e fluxo diretor das nuvens** (`vento.py` via Open-Meteo): vento em superfície (`10 m`, rajadas e pressão ao nível do mar para avaliar empilhamento de água por ventos `S/SE` na Baía de Guanabara), vento em `850 hPa` (ascensão orográfica na Serra dos Pretos Forros) e fluxo diretor em `700 hPa` (tendência de deslocamento montante → jusante, jusante → montante ou estacionário), além da distribuição espacial medida nos pluviômetros e links diretos para os radares do Sumaré e Mendanha.
- **Confirmadores regionais e sinais convergentes** (`bacias_vizinhas.py` e `previos.py`): acompanha em tempo real estações do Alerta Rio nas bacias vizinhas (**Maracanã/Mangue** em São Cristóvão/Tijuca/Alto da Boa Vista e **Acari** em Irajá/Madureira/Anchieta) e referencia as estações do **INEA Alerta de Cheias** (**São Cristóvão · Rio Maracanã** e **Guadalupe · Rio Acari**; aceita feed JSON estruturado opcional via `INEA_FEED_URL`), calculando um **placar de sinais convergentes (0 a 5 mecanismos)** e disparando **pré-alerta antecipado** quando chuva nas cabeceiras/núcleo rápido converge com maré alta, vento S/SE ou saturação regional.
- **Modelagem hidrológica e hidráulica** (`hidrologia.py`): aplica interpolação espacial **IDW ($p=2$)** sobre os 10 pontos da bacia, transformação **SCS-CN** com ajuste de umidade antecedente (**AMC I/II/III** por `96 h`), tempo de concentração de **Kirpich** urbano, **Hidrograma Unitário Triangular**, **Método Racional** em `15 min`, fator de deslocamento da tempestade (**Tucci & Singh**), maré meteorológica barométrica/S-SE, atenuação gravitacional na foz (`ψ_foz`) e classes qualitativas de risco (baixo/moderado/alto/muito alto) pela razão de carga, sem calibração estatística. Uma função separada, `evaluate_forecast_hydrology`, calcula, só para o plano de reserva, uma estimativa separada com a chuva horária prevista nas 24 h seguintes (precisa dos 10 pontos completos): usa a umidade antecedente parcial como limite inferior, a maré da tábua (ou preamar assumida) e uma faixa de incerteza. Os limites: a previsão é horária e pode não captar pancadas fortes e localizadas, e o resultado é uma classe qualitativa, sem calibração, que nunca alimenta o risco em tempo real, as notificações nem a tabela de previsões.
- **Open-Meteo** (`gfs_seamless` + comparativo `icon_seamless` e `minutely_15`): previsão numérica horária de 24 h e tendência sub-horária interpolada (explicitamente rotulada como modelo global, não radar). O GFS alimenta a estimativa de risco de cheia somente nesse plano de reserva, sem chuva medida do Alerta Rio.
- **Previsão para amanhã**: na tela principal, o [CPTEC/INPE](https://servicos.cptec.inpe.br/XML/) informa a condição prevista para o município do Rio, e o GFS/NOAA via Open-Meteo informa o acumulado em milímetros para o bairro selecionado, no mesmo dia civil do Rio. O acumulado exige as 24 horas da série. A previsão do CPTEC é informativa e fica fora do cálculo de risco.

## Painel publicado

O [painel na Vercel](https://monitor-riosrj.vercel.app/) consulta os dados publicados pelo [coletor no GitHub Actions](https://github.com/juanjsales/monitor-riosRJ/actions/workflows/coletar-chuva.yml). A tela mostra o horário da última coleta aceita.

**Relógio da coleta.** O agendamento do GitHub Actions (`schedule`) não serve como relógio de 5 minutos: na prática ele descarta a maioria das execuções e já deixou intervalos de 6 a 10 horas (conferido em 17/12/2026). Ele fica só como reserva. Quem dispara a coleta de verdade, sempre via `POST /api/coletar` na Vercel, que pede o `workflow_dispatch` ao GitHub:

1. **Relógio externo de 5 em 5 minutos** (ex.: cron-job.org, gratuito): `POST https://monitor-riosrj.vercel.app/api/coletar`, com o cabeçalho `X-Cron-Secret: <CRON_SECRET>` quando essa variável estiver definida na Vercel.
2. **Heartbeat da Vercel** (`schedules` no `vercel.json`): a cada 15 minutos, o máximo do plano Hobby, chama a mesma rota.
3. **Autocorreção**: o painel consulta `/api/estado` a cada minuto; se o estado publicado tiver mais de 6 minutos, a própria API dispara uma coleta. Painel aberto nunca fica velho, mesmo se todos os relógios falharem.

O intervalo mínimo entre coletas é de 4 minutos (cooldown na API, vale para todos os disparos; abaixo dos 5 minutos do relógio para nenhum tique ser pulado). Para tudo isso funcionar, crie um token fine-grained restrito a este repositório, com a permissão **Actions: Read and write**, salve-o na Vercel como `GITHUB_TOKEN` (Production) e faça um novo deploy. Sem o token, nenhum disparo sob demanda funciona e sobra só o agendamento falho do GitHub. Renove o token antes de expirar.

O botão **Atualizar** do painel publicado pede a mesma coleta sob demanda, que costuma levar de 1 a 3 minutos. O botão fica oculto no painel local.

A branch `dados-monitor` guarda a base SQLite compactada, o estado mais recente e a avaliação histórica. O coletor restaura a base, acrescenta as leituras e publica os três arquivos em uma única atualização. A Vercel lê os dois JSONs sem executar o coletor.

O ciclo de coleta é adaptativo (**5 min** em tempo seco; **2 min** quando há chuva medida ou Estágio COR ≥ 2) e envia atualizações instantâneas ao navegador via SSE (`/api/stream`). Use `python monitor.py --once` para executar uma coleta avulsa e imprimir o JSON completo. O banco `historico.db` (SQLite WAL) persiste `coletas` (com retenção de 30 dias), `estacoes_medidas`, `previos` e o registro de calibração (`amostras_calibracao` e `episodios_calibracao`, sem expiração). Sem internet, use `python monitor.py --offline` para abrir o replay e as camadas incluídas. A camada **Ruas** requer internet.

Na aba **Replay**, o seletor alterna entre **9 de fevereiro de 2026**, **7 de novembro de 2026** e **4 de fevereiro de 2024** (reanálise ERA5). Nos episódios de 2026, a faixa turquesa é a janela de acumulação dos pluviômetros, os marcadores azuis são pontos da tábua de Ilha Fiscal e os âmbar são registros com horário conhecido.

A seção **Base Científica, Técnica e Documental** (alimentada por `referencias.json`) reúne estudos morfométricos e hidrológicos da bacia (`62,85 km²`, `Kc = 1,28`, encurtamento de `6,43 km` no Canal do Cunha), obras de referência da COPPE/UFRJ, manuais da Rio-Águas e registros jornalísticos/COR. O sistema destaca explicitamente que não há sensor fluviométrico público em tempo real no leito do Faria–Timbó.

Use **Caminho da água** para seguir os dois ramos até a saída sul do Canal do Fundão, **Bairros** para alternar os limites oficiais e **Guanabara** para abrir a vista da baía e de Ilha Fiscal. Clique em um rio para consultar o nome cadastrado na camada municipal. A vista da baía usa as malhas do IBGE e funciona offline.

## Cabeceiras e sentido do percurso

- **Todos os 21 rios e canais da camada municipal.** `cartografia.py` e `hidrografia.json` agora registram a nascente/origem cartografada de todos os 21 cursos d'água (`cod_hidro`), diferenciando nascentes de encosta (`Rio Faria`, `Rio Timbó`, `Rio Jacaré`, `Rio dos Frangos`, `Rio Méier` e tributário do Timbó no Complexo do Alemão), cabeceiras em galeria/canalização urbana (`Rio Faleiro`, `Rio Salgado`, `Rio Dom Carlos`, `Canal do Cunha`, `Canal de Benfica`), canais de drenagem da planície (`Canal de Manguinhos`, `Vila do João`, `Conjunto Esperança`, `Eixo 300` e tributários) e a confluência formadora (`Canal Faria–Timbó`). No painel, todos os losangos são clicáveis e há uma lista interativa expansível logo abaixo da legenda.
- **Faria e Timbó no Caminho da água.** A Rio-Águas identifica a vertente da Serra dos Pretos Forros para o Faria (Água Santa/Piedade) e a Serra do Juramento/Misericórdia para o Timbó (Cavalcanti). Os losangos verdes (`#c9eb89`) indicam nascentes cartografadas de encosta e os turquesa (`#86e2d5`) indicam inícios em galeria, canal de drenagem ou confluência. [Manual da Rio-Águas](https://fundacaorioaguas.prefeitura.rio/wp-content/uploads/sites/48/2022/05/Arte_Livro_Rios_do_Rio_28x28CM_Fechado_Final_Atualizado_Abr_2021_final.pdf#page=84) · [Material educativo da Fiocruz](https://museudavida.fiocruz.br/images/Publicacoes_Educacao/PDFs/ExpoRios/ApresentacaoContextoRioFariaTimbo.pdf#page=1)
- **Confluência e saída.** O eixo municipal permite seguir Faria e Timbó até a confluência, passando pelo Faria–Timbó, pelo trecho final do Jacaré e pelo Cunha. Entre a foz do Cunha e a água aberta, a linha âmbar representa a saída sul do Fundão em um eixo esquemático traçado entre as margens cartografadas do OpenStreetMap. As setas mostram a rota ilustrativa da drenagem. No canal de maré, a corrente pode inverter. O painel não estima o sentido instantâneo nem a velocidade da corrente. [Plano de drenagem](https://www.rio.rj.gov.br/dlstatic/10112/5302963/4152314/PMSB_DRENAGEMEMANEJODEAGUASPLUVIAIS.pdf#page=54) · [Estudo sobre a saída sul](https://jgeotec.com.br/wp-content/uploads/2023/05/IDENTIFICACAO-DE-POLUICAO-HIDRICA-A-PARTIR-DE-TECNICAS-DE-SENSORIAMENTO-REMOTO-CASO-DE-ESTUDO-DO.pdf#page=3) · [Estudo de circulação da UFRJ](https://w1files.solucaoatrio.net.br/atrio/ufrj-peno_upl/THESIS/6000167/2015_mestrando_gabriela_veronica_buraschi_20200404234927370.pdf#page=94) · [Margens do OpenStreetMap](https://www.openstreetmap.org/copyright)

`python percurso.py` recompõe e valida a ligação pelos nós dirigidos da camada municipal incluída. A edição da geometria do Fundão fica em `percurso.py`.

## Pré-avisos silenciosos

O teste exige chuva prevista ≥15 mm em 1 h ou ≥25 mm em 3 h no trecho baixo ou simultaneamente nos ramos Faria e Timbó. A janela precisa terminar até duas horas antes ou depois de uma preamar. Cada preamar coincidente é registrada uma vez em SQLite, com a previsão e o contexto da chuva medida. Este modo produz registros locais. Quando faltar cobertura de maré para as próximas 24 h, o painel marca a avaliação como indisponível.

`mares.json` inclui os recortes de 2024 das tábuas do CHM, os episódios de 2026 e cobertura contínua do modelo FES2022 via Lua e Maré de **10 de dezembro de 2026 a 31 de dezembro de 2027** (expirando em 1º de janeiro de 2028, com suspensão antecipada quando faltar cobertura para as próximas 24 h). Para estender a cobertura, acrescente um período ao mesmo arquivo com fonte, início, fim e extremos com fuso explícito, preservando os recortes históricos.

O painel apresenta quatro casos históricos com arquivos de previsão efetivamente emitida, disponíveis offline no pacote. Use `python avaliar.py` para refazer a consulta e o teste. Consulte **RESULTADOS.md** para os resultados e as limitações.

O botão **Avaliação histórica** abre a comparação na mesma página. O teste de chuva medida aplica às leituras de Piedade e Grande Méier os limiares experimentais de 10 mm em 15 min ou 15 mm em 1 h. A variante com maré exige preamar prevista a até duas horas da leitura. A cobertura mostra os intervalos de 15 min com ambas as durações presentes nas duas estações. Máximos de 15 min ou 1 h publicados em boletins podem confirmar um gatilho mesmo quando a série tem lacunas. Com a hora do máximo desconhecida, o teste considera todo o intervalo informado no boletim.

Para incluir controles, cadastre em `episodios.json` janelas chuvosas verificadas sem ocorrência, com `control: true`, fonte e horários com fuso. O cálculo de falsos alarmes usa controles com cobertura completa. Para calcular antecedência em um caso positivo, registre o início documentado em `onset`, com fuso.

## Conferência do replay

O arquivo `fevereiro-2024.json` guarda os acumulados por ponto e a série horária bruta de Manguinhos em `audit.samples`. As chaves são horários UTC de término da janela. Cada acumulado é a soma dos últimos 1, 3 ou 24 totais horários, incluindo o horário em exibição. Uma hora ausente produz uma lacuna na janela correspondente. Para baixar novamente o mapa e o replay, execute `python monitor.py --preparar`.

- [Hidrografia da Fundação Rio-Águas e IPP](https://pgeo3.rio.rj.gov.br/arcgis/rest/services/Meio_Ambiente/Hidrografia/MapServer/0)
- [Boletim do COR de 4 de fevereiro de 2024](https://cor.rio/municipio-do-rio-entrou-no-estagio-3-as-18h35-deste-domingo-04-02-2024/)
- [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api)
- [Tábua de marés de Ilha Fiscal de 2024](https://www.marinha.mil.br/chm/sites/www.marinha.mil.br.chm/files/dados_de_mare/41_-_porto_do_rio_de_janeiro_2024_ok.pdf#page=1)

## Registro de episódios para calibração

Cada coleta grava uma amostra compacta em `amostras_calibracao` (classe de risco, razão de carga e faixa, chuva IDW de 15 min a 96 h, maré, estágio do COR, gatilho de chuva medida e indisponibilidade da fonte), sem prazo de expiração. Amostras relevantes (classe moderado ou acima, ou gatilho de 10 mm/15 min ou 15 mm/1 h em Piedade/Grande Méier) são segmentadas em `episodios_calibracao`, unindo amostras separadas por até 90 minutos. O desfecho de cada episódio é rotulado manualmente com a fonte:

```bash
python calibracao.py listar
python calibracao.py rotular <id> alagou --inicio 2026-12-20T21:40-03:00 --fonte "Balanço do COR" --nota "Rua Leopoldo Bulhões"
python calibracao.py resumo
```

Desfechos confirmados em campo também podem ficar versionados em `KNOWN_LABELS` no `calibracao.py`, para o rótulo sobreviver à reconstrução dos episódios e à troca da base publicada; um rótulo manual já gravado na base tem precedência. O primeiro é o episódio de 19 de dezembro de 2026 (classe máxima alto, razão de carga 1,072): relato da página O Grito de Higienópolis registrou o rio no limite máximo às 18h20 BRT e comentário posterior registrou que não transbordou, então o desfecho é `nao_alagou`, um quase-evento, não uma noite calma.

As enchentes de 9 de fevereiro e 7 de novembro de 2026 entram semeadas como episódios históricos reconstruídos de boletins, rotulados como alagamento e fora da matriz, porque os limiares do modelo foram conferidos nelas. O resumo traz a matriz de acerto da classe alto ou acima (acerto, falso alarme, perdido) e a antecedência dos episódios rotulados, e vai publicado no `estado.json` como `calibracao`. A classe continua qualitativa e não calibrada até haver episódios rotulados suficientes para estimar probabilidade com base empírica.
