'use strict';
/**
 * 出厂默认大模型供应商（用户提供的 United Imaging AI Gateway，OpenAI 兼容协议）。
 * 仅在本地没有任何 Provider 时写入一次；之后用户可在「模型管理」中修改/删除。
 */
module.exports = {
  DEFAULT_PROVIDER: {
    name: 'United Imaging AI Gateway',
    base_url: 'https://ai-gw.united-imaging.com/v1',
    api_key: '<YOUR_API_KEY>',
    protocol: 'openai',
    enabled: true
  }
};
