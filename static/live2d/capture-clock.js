let timer;
self.onmessage = ({data: hidden}) => {
    clearInterval(timer);
    if (hidden) timer = setInterval(() => self.postMessage(null), 34);
};
