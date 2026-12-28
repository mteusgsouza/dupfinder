# DupFinder

Programa para Windows que encontra imagens repetidas ou muito parecidas em uma pasta, sugere qual manter e manda para a Lixeira só as que você confirmar.

![Tela do DupFinder com grupos de imagens parecidas. As que vão sair têm um X vermelho.](docs/tela.png)

## Para que serve

Pastas de fotos e prints enchem de repetidas: a mesma foto salva duas vezes, a versão menor que veio pelo WhatsApp, dez prints seguidos da mesma cena. Conferir uma por uma demora, e apagar no olho é arriscado.

O DupFinder faz a parte chata:

- **Acha as repetidas**, mesmo com outro nome, tamanho ou formato.
- **Junta em grupos** e mostra lado a lado, com o motivo de cada sugestão.
- **Sugere qual manter**, dando preferência à de melhor qualidade.
- **Deixa a decisão com você.** Nada sai da pasta sem confirmação, e dá para restaurar depois.
- **Corta PNG e JPEG sem perder qualidade**, sem precisar abrir outro programa.

Tudo roda no seu computador. Nenhuma imagem é enviada para a internet.

## Como abrir

O DupFinder funciona no Windows 10 e 11, de duas formas. A tela e o total de imagens removidas são os mesmos nas duas.

### Pelo programa (.exe)

1. Abra a [página da versão mais recente](https://github.com/mteusgsouza/dupfinder/releases/latest) e baixe o `DupFinder.exe`.
2. Dê dois cliques nele.

Ele abre em uma janela própria, em alguns segundos, e não precisa de instalação nem do Python.

O programa não tem assinatura digital, que é paga. Por isso, na primeira vez, o Windows pode mostrar "O Windows protegeu o computador". Clique em **Mais informações** e depois em **Executar assim mesmo**. Se preferir não confiar no arquivo pronto, use o código, como explicado a seguir, ou [gere o seu .exe](#gerar-o-exe).

### Pelo código

Você precisa do [Python](https://www.python.org/downloads/) 3.12 ou mais novo.

1. Nesta página, clique em **Code** e depois em **Download ZIP**. Extraia o arquivo em uma pasta.
2. Dê dois cliques em `DupFinder.bat`.

Na primeira vez ele instala o que precisa, o que leva cerca de 1 minuto e usa a internet. Depois disso, abre direto no navegador e funciona sem conexão.

Deixe a janela preta aberta enquanto usa. Para encerrar, feche-a.

## Como usar

1. Escolha a pasta e clique em **Procurar repetidas**. As subpastas entram junto, a menos que você desmarque a opção.
2. Veja os grupos. A primeira imagem de cada um é a que o programa sugere manter, e as que têm um X vermelho estão marcadas para sair.
3. Clique em uma imagem para marcar ou desmarcar. Em cada grupo, **Aceitar sugestão** marca todas menos a primeira, e **Manter todas** desmarca tudo.
4. Na dúvida, clique em **Comparar** para ver as imagens grandes.
5. A barra de baixo mostra quantas estão selecionadas e quanto ocupam. Clique em **Mover para a Lixeira** e confirme.

O espaço no disco só é liberado quando você esvazia a Lixeira.

### O que já vem marcado

| O que aparece | O que significa | Vem marcada? |
|---|---|---|
| Arquivo idêntico | Mesmo arquivo, byte a byte | Sim |
| Resolução menor, menos nítida, arquivo menor, mesma imagem | Mesma imagem salva de outro jeito: WhatsApp, redimensionada, outro formato | Sim |
| Parecida | Mesma cena: fotos ou prints em sequência, recorte leve, legenda | Não, você decide |

### Quanto as imagens podem ser diferentes

O seletor no alto da tela muda o que entra no mesmo grupo:

| Nível | O que junta |
|---|---|
| **Só cópias** | Apenas a mesma imagem, mesmo que em outro tamanho ou formato |
| **Muito parecidas** (padrão) | As cópias e também imagens quase iguais, como prints seguidos |
| **Parecidas** | Aceita diferenças maiores, então pede mais atenção na hora de escolher |

Se a pasta tem muitas imagens, comece por **Só cópias**, limpe tudo e depois passe para **Muito parecidas**.

### Atalhos ao comparar

| Tecla | O que faz |
|---|---|
| Setas | Trocam uma imagem pela outra no mesmo lugar, o que deixa as diferenças evidentes |
| D | Marca ou desmarca a imagem aberta |
| Esc | Fecha |

Clique na imagem para ampliar.

### Total já removido

No alto fica o total que já foi para a Lixeira, somando todas as vezes que você usou o programa. Para zerar, feche o DupFinder e apague o arquivo `historico.json`, que fica na pasta `%LOCALAPPDATA%\DupFinder`. Cole esse endereço no Explorador de Arquivos para chegar lá.

## Cortar e editar

Abra a imagem em **Comparar**, clique em **Cortar** e arraste para escolher a parte que fica.

- **Proporção:** ao escolher 16:9, 1:1 ou outra, ela fica travada e você só muda o tamanho e a posição. A tecla **P** passa para a próxima.
- **Teclado:** as setas movem a área, e Shift com as setas muda o tamanho.
- **Print de dois monitores:** use **Tela esquerda** ou **Tela direita**.
- **Salvar como cópia** cria "nome - corte.png" ao lado e não toca na original.
- **Substituir a original** mantém o nome do arquivo e manda a original para a Lixeira como "nome - original.png".

O corte mantém data, perfil de cor, DPI e dados da câmera. Só mudam as medidas anotadas, e a miniatura embutida da foto inteira é apagada. Antes de salvar, o programa compara o resultado com a original e desiste se algo estiver diferente.

| Formato | Como corta |
|---|---|
| PNG | Em qualquer ponto |
| JPEG | O começo do corte encaixa de 8 em 8 ou de 16 em 16 pontos. Sem isso, a foto teria que ser comprimida de novo |
| Outros formatos, imagens animadas e fotos com HDR ou vídeo embutido | Não corta e avisa o motivo, para não perder nada |

**Abrir no app padrão** abre a imagem no programa padrão do Windows, para desenhar, escrever ou ajustar cores. Esse programa salva do jeito dele, então a qualidade e a data podem mudar.

## Como ele decide

### Se duas imagens são a mesma

1. Lê cada arquivo e guarda um resumo dele: a assinatura do conteúdo e algumas miniaturas.
2. Compara os resumos para achar candidatas a cópia, o que é rápido mesmo com milhares de imagens.
3. Reabre as candidatas e compara em resolução maior, pedaço por pedaço. É isso que separa dois comprovantes do mesmo banco com valores diferentes.

### Se são só parecidas

- **Compara com o resto da pasta.** Em prints de uma live ou de um jogo, o cenário se repete em todos. Duas imagens só entram no mesmo grupo se estiverem bem mais próximas entre si do que é comum naquela cena.
- **Usa o horário do arquivo como apoio.** Imagens salvas com poucos segundos de diferença ganham um limite mais folgado, mas ainda precisam ser parecidas. Se muitos arquivos têm o mesmo horário, como em uma pasta copiada de uma vez, o horário é ignorado.
- **Entende print de dois monitores.** Cada metade é comparada em separado.

### Qual manter

Entre cópias, a ordem de preferência é:

1. maior resolução;
2. mais nítida (só em PNG, BMP e TIFF);
3. arquivo maior;
4. nome sem "(1)" ou "Cópia";
5. arquivo mais antigo.

Entre parecidas do mesmo tamanho, fica a que mais se parece com as outras do grupo. O programa não avalia se alguém piscou ou qual pose ficou melhor.

## Segurança e privacidade

- As imagens vão para a Lixeira do Windows, de onde dá para restaurar.
- Pendrives e pastas de rede não têm Lixeira. Neles, as imagens vão para a pasta `_DupFinder_removidas`, dentro da pasta escolhida, e não entram no total.
- Se um arquivo mudou depois da leitura, ou se a imagem que ficaria sumiu, ele não é tocado e o programa avisa.
- A página só pode ser aberta no seu próprio computador, não por outros aparelhos da rede.

## Limites

- Lê JPG, PNG, WebP, GIF, BMP, TIFF, AVIF e HEIC. Não compara vídeos nem fotos RAW.
- Não encontra imagens espelhadas, giradas à mão ou com recorte grande (acima de uns 10%). Versões em preto e branco ou com brilho muito alterado também podem escapar.
- Telas de jogo iguais com números ou textos diferentes (placar, ficha de jogador) ainda podem aparecer como parecidas.

## Para mexer no código

O servidor é Python puro, sem framework, e a tela é HTML, CSS e JavaScript sem etapa de build.

| Arquivo | O que faz |
|---|---|
| `dupfinder/engine.py` | Leitura, comparação e escolha. Os limites ficam em `COPY`, `LEVELS` e `CLOSE_BLOCK` |
| `dupfinder/scene.py` | Decide quais imagens diferentes mostram a mesma cena |
| `dupfinder/server.py` | Servidor local que atende a tela |
| `dupfinder/web/` | A tela |
| `dupfinder/window.py` | Janela própria, usada pelo .exe |
| `dupfinder/crop.py` e `dupfinder/saving.py` | Corte sem perda e troca segura do arquivo |
| `dupfinder/trash.py` | Lixeira e pasta separada |
| `exe/` | Geração do .exe |

Abra o `DupFinder.bat` uma vez para criar o ambiente. Depois, para rodar pelo terminal:

```powershell
.venv\Scripts\python -m dupfinder
```

As opções são `--port` (a porta padrão é 8765), `--no-browser` (não abre o navegador) e `--history` (outro arquivo para o total removido).

Para rodar os testes:

```powershell
.venv\Scripts\python -m unittest
```

### Gerar o .exe

```powershell
.venv\Scripts\python -m pip install -r exe\requirements.txt
```

```powershell
.venv\Scripts\python exe\build.py
```

O resultado fica na pasta `dist`: o `DupFinder.exe` e o `LICENCAS.txt`, com as licenças das bibliotecas que vão dentro dele. Ao distribuir o programa, mande os dois juntos.

## Licença

O código usa a licença [MIT](LICENSE). Você pode usar, modificar e distribuir, desde que mantenha o aviso de autoria.

O `DupFinder.exe` leva junto bibliotecas de outras pessoas. As que leem HEIC são GPL, então o .exe como um todo segue a GPL. Os detalhes estão no `LICENCAS.txt` que o acompanha.
